"""The sleep hold that keeps a multi-hour batch alive.

Reading a pile of CVs is hours of waiting on the local model, and none of it
looks like activity to Windows, so an idle machine would sleep part way
through. These tests cover the hold itself and, separately, that the batch
runner still takes one - the hold is invisible when it works, so nothing else
would notice it being dropped in a refactor.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Any, Dict, List

import pytest

from backend.core import power
from backend.core.power import keep_awake
from backend.services.batch import runner

ON_WINDOWS = sys.platform == "win32"
windows_only = pytest.mark.skipif(not ON_WINDOWS, reason="the hold is a Windows API")


class TestTheContextManager:
    """It must never be the reason a batch fails to start."""

    def test_the_block_runs_and_a_bool_is_yielded(self):
        with keep_awake("a test") as held:
            assert isinstance(held, bool)

    def test_the_hold_is_released_when_the_block_raises(self, monkeypatch):
        released: List[str] = []

        def acquire(reason: str):
            return lambda: released.append(reason)

        monkeypatch.setattr(power, "_WINDOWS", True)
        monkeypatch.setattr(power, "_power_request", acquire)

        with pytest.raises(RuntimeError):
            with keep_awake("a failing batch"):
                raise RuntimeError("the batch blew up")

        assert released == ["a failing batch"]

    def test_a_failure_to_release_is_swallowed(self, monkeypatch):
        """The run is over either way; a release error must not mask the result."""
        def acquire(reason: str):
            def release():
                raise OSError("the handle went away")
            return release

        monkeypatch.setattr(power, "_WINDOWS", True)
        monkeypatch.setattr(power, "_power_request", acquire)

        with keep_awake("a batch") as held:
            assert held is True

    def test_nothing_is_attempted_off_windows(self, monkeypatch):
        called: List[str] = []
        monkeypatch.setattr(power, "_WINDOWS", False)
        monkeypatch.setattr(power, "_power_request",
                            lambda reason: called.append("power") or (lambda: None))
        monkeypatch.setattr(power, "_execution_state",
                            lambda reason: called.append("state") or (lambda: None))

        with keep_awake("a batch") as held:
            assert held is False
        assert called == []

    def test_the_older_call_is_tried_when_the_power_request_is_refused(self, monkeypatch):
        """A Modern Standby machine takes the first; something else may not."""
        used: List[str] = []

        def refuse(reason: str):
            raise OSError("not supported here")

        def accept(reason: str):
            used.append(reason)
            return lambda: used.append("released")

        monkeypatch.setattr(power, "_WINDOWS", True)
        monkeypatch.setattr(power, "_power_request", refuse)
        monkeypatch.setattr(power, "_execution_state", accept)

        with keep_awake("a batch") as held:
            assert held is True
        assert used == ["a batch", "released"]

    def test_the_batch_still_runs_when_windows_refuses_both(self, monkeypatch, caplog):
        def refuse(reason: str):
            raise OSError("no")

        monkeypatch.setattr(power, "_WINDOWS", True)
        monkeypatch.setattr(power, "_power_request", refuse)
        monkeypatch.setattr(power, "_execution_state", refuse)

        ran = False
        with caplog.at_level("WARNING"):
            with keep_awake("a batch") as held:
                ran = True
        assert ran is True
        assert held is False
        # The recruiter is told, because the run can now be interrupted.
        assert any("would not hold off sleep" in record.message for record in caplog.records)


@windows_only
class TestAgainstTheRealPowerManager:
    """Return values prove nothing on their own; these ask the OS."""

    def test_a_power_request_is_recorded_by_the_kernel(self):
        """Clearing a request that was set succeeds; clearing it twice does not.

        If PowerSetRequest had quietly done nothing, the first clear would fail
        too, so the pair is what shows the hold was real. powercfg /requests
        would say the same, but it needs administrator rights.
        """
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
        kernel32.PowerClearRequest.restype = wintypes.BOOL

        release = power._power_request("Local ATS test")
        handle = release.__closure__[0].cell_contents

        first = kernel32.PowerClearRequest(handle, power._POWER_REQUEST_SYSTEM_REQUIRED)
        second = kernel32.PowerClearRequest(handle, power._POWER_REQUEST_SYSTEM_REQUIRED)
        kernel32.CloseHandle(handle)

        assert bool(first) is True, "the request the code set could not be cleared"
        assert bool(second) is False, "clearing twice succeeded, so nothing was tracked"

    def test_the_execution_state_is_set_then_cleared(self):
        """Read the state back out of the power manager either side of the hold."""
        powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
        powrprof.CallNtPowerInformation.argtypes = [
            ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
        ]
        powrprof.CallNtPowerInformation.restype = ctypes.c_long
        SYSTEM_EXECUTION_STATE = 16

        def state():
            out = wintypes.ULONG(0)
            status = powrprof.CallNtPowerInformation(
                SYSTEM_EXECUTION_STATE, None, 0, ctypes.byref(out), ctypes.sizeof(out)
            )
            if status:
                pytest.skip(f"CallNtPowerInformation refused: {status:#x}")
            return out.value

        assert not state() & power._ES_SYSTEM_REQUIRED, "a hold was already in place"
        release = power._execution_state("Local ATS test")
        try:
            assert state() & power._ES_SYSTEM_REQUIRED, "the hold did not reach the power manager"
        finally:
            release()
        assert not state() & power._ES_SYSTEM_REQUIRED, "the hold outlived its release"

    def test_the_display_is_left_alone(self):
        """Someone starting a batch and going home does not want the monitor lit.

        ES_DISPLAY_REQUIRED is 0x2; only the system bit may be asked for.
        """
        assert power._ES_SYSTEM_REQUIRED == 0x1
        assert not (power._ES_CONTINUOUS | power._ES_SYSTEM_REQUIRED) & 0x2
        # PowerRequestDisplayRequired is 0, PowerRequestSystemRequired is 1.
        assert power._POWER_REQUEST_SYSTEM_REQUIRED == 1


class TestTheBatchRunnerTakesAHold:
    """A tripwire: the hold works silently, so only a test notices it going."""

    def test_run_job_holds_sleep_off_around_the_whole_job(self, monkeypatch):
        events: List[str] = []

        import contextlib

        @contextlib.contextmanager
        def recorder(reason: str):
            events.append(f"hold {reason}")
            try:
                yield True
            finally:
                events.append("release")

        def fake_job(job_id: int, force: bool) -> Dict[str, Any]:
            events.append(f"job {job_id} force={force}")
            return {"job_id": job_id, "status": "completed"}

        monkeypatch.setattr(runner, "keep_awake", recorder)
        monkeypatch.setattr(runner, "_run_job", fake_job)

        summary = runner.run_job(7, force=True)

        assert summary["status"] == "completed"
        # The hold must be taken before the first CV and released after the last.
        assert events == ["hold Local ATS is reading CVs (job 7)", "job 7 force=True", "release"]

    def test_the_hold_is_released_when_a_job_raises(self, monkeypatch):
        events: List[str] = []

        import contextlib

        @contextlib.contextmanager
        def recorder(reason: str):
            try:
                yield True
            finally:
                events.append("release")

        def exploding_job(job_id: int, force: bool):
            raise RuntimeError("the database vanished")

        monkeypatch.setattr(runner, "keep_awake", recorder)
        monkeypatch.setattr(runner, "_run_job", exploding_job)

        with pytest.raises(RuntimeError):
            runner.run_job(1)

        assert events == ["release"], "a crashed job would leave the machine awake for ever"

    def test_a_model_download_holds_sleep_off_too(self, monkeypatch):
        """Eighteen gigabytes on a home connection is its own overnight wait."""
        import contextlib

        from backend.services.llm import pulls

        seen: List[str] = []

        @contextlib.contextmanager
        def recorder(reason: str):
            seen.append(reason)
            try:
                yield True
            finally:
                seen.append("released")

        class FakeProvider:
            def __init__(self, settings):
                pass

            def pull_model(self, model, on_progress=None):
                seen.append(f"pulling {model}")

            def close(self):
                pass

        monkeypatch.setattr(pulls, "keep_awake", recorder)
        monkeypatch.setitem(
            sys.modules, "backend.services.llm.ollama",
            type(sys)("backend.services.llm.ollama"),
        )
        sys.modules["backend.services.llm.ollama"].OllamaProvider = FakeProvider

        job = pulls.PullJob(model="qwen3:14b")
        pulls._run(job, settings=None)

        assert seen == [
            "Local ATS is downloading the model qwen3:14b",
            "pulling qwen3:14b",
            "released",
        ]

    def test_the_reason_names_the_application(self):
        """It is what Windows shows in powercfg /requests, so it must be legible."""
        seen: List[str] = []

        import contextlib

        @contextlib.contextmanager
        def recorder(reason: str):
            seen.append(reason)
            yield True

        import unittest.mock as mock

        with mock.patch.object(runner, "keep_awake", recorder), \
             mock.patch.object(runner, "_run_job", lambda job_id, force: {}):
            runner.run_job(42)

        assert "Local ATS" in seen[0]
        assert "42" in seen[0]
