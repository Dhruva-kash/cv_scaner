"""Ask Windows not to sleep while a batch is running.

A pile of twenty CVs is a run of several hours, and none of it looks like
activity to the Windows power manager: reading one CV is a single long wait on
the local model, with no key press, no mouse move and no change of window
focus. So the default "sleep after 30 minutes" applies, the machine sleeps part
way through, and the recruiter comes back to a half-finished pile.

Two APIs hold that off. ``PowerSetRequest`` is the documented one, it is the
only one that holds on a Modern Standby machine (most laptops sold since
Windows 10), and it names itself in ``powercfg /requests``, so the hold can be
seen from outside this process. ``SetThreadExecutionState`` is the older call,
kept as a fallback for anything the first one is refused on.

Only sleep is held off. The screen is left to switch off on its own schedule,
which is what someone starting a batch and going home wants.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

from backend.core.logging_config import get_logger

logger = get_logger(__name__)

_WINDOWS = sys.platform == "win32"

# winnt.h POWER_REQUEST_TYPE. Only the system hold is taken:
# PowerRequestDisplayRequired would keep the monitor lit all night as well.
_POWER_REQUEST_SYSTEM_REQUIRED = 1

# winbase.h REASON_CONTEXT: version 0, and the flag saying the reason is given
# as a plain string rather than a resource id inside a message DLL.
_POWER_REQUEST_CONTEXT_VERSION = 0
_POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x1

# winbase.h SetThreadExecutionState flags: hold the state until it is cleared
# (ES_CONTINUOUS) and count the system as in use (ES_SYSTEM_REQUIRED).
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _power_request(reason: str) -> Callable[[], None]:
    """Hold off sleep with PowerSetRequest. Returns the matching release."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _Detailed(ctypes.Structure):
        _fields_ = [
            ("LocalizedReasonModule", wintypes.HMODULE),
            ("LocalizedReasonId", wintypes.ULONG),
            ("ReasonStringCount", wintypes.ULONG),
            ("ReasonStrings", ctypes.POINTER(wintypes.LPWSTR)),
        ]

    class _Reason(ctypes.Union):
        # Declared in full rather than flattened to the one member used, so the
        # struct handed over is the size the kernel expects to read.
        _fields_ = [("Detailed", _Detailed), ("SimpleReasonString", wintypes.LPWSTR)]

    class _ReasonContext(ctypes.Structure):
        _fields_ = [
            ("Version", wintypes.ULONG),
            ("Flags", wintypes.DWORD),
            ("Reason", _Reason),
        ]

    kernel32.PowerCreateRequest.argtypes = [ctypes.POINTER(_ReasonContext)]
    kernel32.PowerCreateRequest.restype = wintypes.HANDLE
    kernel32.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
    kernel32.PowerSetRequest.restype = wintypes.BOOL
    kernel32.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
    kernel32.PowerClearRequest.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    context = _ReasonContext(
        Version=_POWER_REQUEST_CONTEXT_VERSION,
        Flags=_POWER_REQUEST_CONTEXT_SIMPLE_STRING,
    )
    context.Reason.SimpleReasonString = reason

    handle = kernel32.PowerCreateRequest(ctypes.byref(context))
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel32.PowerSetRequest(handle, _POWER_REQUEST_SYSTEM_REQUIRED):
        error = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        raise ctypes.WinError(error)

    def release() -> None:
        kernel32.PowerClearRequest(handle, _POWER_REQUEST_SYSTEM_REQUIRED)
        kernel32.CloseHandle(handle)

    return release


def _execution_state(reason: str) -> Callable[[], None]:
    """Hold off sleep with SetThreadExecutionState. Returns the matching release.

    The state belongs to the calling thread and is dropped when that thread
    ends, so acquire and release must happen on one thread. ``keep_awake`` is a
    context manager for exactly that reason.
    """
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
    kernel32.SetThreadExecutionState.restype = ctypes.c_uint32

    if not kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED):
        raise OSError("SetThreadExecutionState would not take the request")

    def release() -> None:
        kernel32.SetThreadExecutionState(_ES_CONTINUOUS)

    return release


@contextmanager
def keep_awake(reason: str) -> Iterator[bool]:
    """Hold off system sleep for the duration of the block.

    ``reason`` is what Windows shows against the hold in ``powercfg /requests``,
    so it should name the application and what it is busy with.

    Yields True if a hold was taken. Never raises and never blocks the caller:
    on any other platform, or if Windows refuses both calls, the block runs with
    the machine free to sleep exactly as before. A batch that runs is worth more
    than one that refuses to start over a power setting.
    """
    release: Optional[Callable[[], None]] = None

    if _WINDOWS:
        attempts = (
            ("a power request", _power_request),
            ("the thread execution state", _execution_state),
        )
        for describe, acquire in attempts:
            try:
                release = acquire(reason)
            except Exception as exc:  # noqa: BLE001 - fall through to the next way
                logger.debug("Could not hold off sleep with %s: %s", describe, exc)
                continue
            logger.info("Sleep held off with %s: %s", describe, reason)
            break
        else:
            logger.warning(
                "Windows would not hold off sleep, so a long run may be interrupted if "
                "the machine is left alone. Set the power plan to never sleep to be sure."
            )

    try:
        yield release is not None
    finally:
        if release is not None:
            try:
                release()
            except Exception as exc:  # noqa: BLE001 - the run is over either way
                logger.debug("Could not release the sleep hold: %s", exc)
            else:
                logger.info("Sleep allowed again: %s", reason)
