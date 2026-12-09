"""Tesseract carried inside the exe, so a scan can be read on a bare PC.

Tesseract is a separate program, not a Python package, and asking an end user to
install it before they can open a scanned CV is a step they will not take. So
the build puts a copy inside the exe and the resolver prefers it.

Both halves of that live here on purpose. The spec asks `collect_for_build`
what to put in and where; the engine asks `bundled_binary` where to find it.
If one side ever moved, the other would move with it.

Only what `tesseract.exe` actually loads is bundled. Its folder holds 55 DLLs
and 658 MB of language data, most of it for the training tools and for
languages nobody here reads; the import table says which 33 DLLs matter, and
they come to about 48 MB with English.
"""
from __future__ import annotations

import os
import shutil
import sys
from typing import List, Optional, Tuple

# Where the files sit inside the bundle. A folder of its own, so none of these
# names can collide with a DLL the application itself carries.
BUNDLE_DIR = "tesseract"
TESSDATA_DIR = os.path.join(BUNDLE_DIR, "tessdata")
DOC_DIR = os.path.join(BUNDLE_DIR, "doc")

BINARY_NAME = "tesseract.exe" if os.name == "nt" else "tesseract"

# The usual Windows install locations, in the order the engine has always
# tried them.
INSTALL_ROOTS = (
    r"C:\Program Files\Tesseract-OCR",
    r"C:\Program Files (x86)\Tesseract-OCR",
)

# English only. Every other language is a 1-6 MB file that can be dropped into
# `tessdata` beside the exe by anyone who needs it.
LANGUAGES = ("eng",)

# Tesseract's own licence and credits, which Apache 2.0 requires to travel with
# a redistributed copy.
LICENCE_FILES = ("LICENSE", "AUTHORS")


# ---------------------------------------------------------------------------
# Runtime: where the bundled copy is, if this is a frozen build that has one
# ---------------------------------------------------------------------------

def _bundle_root() -> Optional[str]:
    """The folder PyInstaller unpacked us into, or None when not frozen."""
    if not getattr(sys, "frozen", False):
        return None
    root = getattr(sys, "_MEIPASS", None)
    return root if root and os.path.isdir(root) else None


def bundled_binary() -> Optional[str]:
    """The tesseract carried inside this exe, or None if there is not one."""
    root = _bundle_root()
    if not root:
        return None
    binary = os.path.join(root, BUNDLE_DIR, BINARY_NAME)
    return binary if os.path.isfile(binary) else None


def bundled_tessdata() -> Optional[str]:
    """The language data beside that copy, which it must be pointed at."""
    root = _bundle_root()
    if not root:
        return None
    folder = os.path.join(root, TESSDATA_DIR)
    return folder if os.path.isdir(folder) else None


# ---------------------------------------------------------------------------
# Build: which files to put in
# ---------------------------------------------------------------------------

def installation(root: Optional[str] = None) -> Optional[str]:
    """Find an installed Tesseract to copy from, or None if there is none."""
    if root:
        return root if os.path.isfile(os.path.join(root, BINARY_NAME)) else None

    on_path = shutil.which("tesseract")
    candidates = ([os.path.dirname(on_path)] if on_path else []) + list(INSTALL_ROOTS)
    for candidate in candidates:
        if candidate and os.path.isfile(os.path.join(candidate, BINARY_NAME)):
            return candidate
    return None


def required_libraries(root: str) -> List[str]:
    """The DLLs from Tesseract's own folder that its exe really loads.

    Read out of the import tables rather than listed by hand, so a different
    Tesseract build brings its own answer instead of this going stale.
    `pefile` does the reading; PyInstaller depends on it on Windows, so it is
    always present where a build runs. It is imported here, inside the
    function, because nothing at runtime needs it.
    """
    import pefile

    beside = {}
    for name in os.listdir(root):
        if name.lower().endswith(".dll"):
            beside[name.lower()] = os.path.join(root, name)

    needed: dict = {}
    seen = set()
    queue = [os.path.join(root, BINARY_NAME)]

    while queue:
        path = queue.pop()
        key = os.path.basename(path).lower()
        if key in seen:
            continue
        seen.add(key)

        try:
            image = pefile.PE(path, fast_load=True)
            image.parse_data_directories(
                directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]]
            )
            imported = [
                entry.dll.decode("ascii", "replace")
                for entry in getattr(image, "DIRECTORY_ENTRY_IMPORT", []) or []
            ]
            image.close()
        except Exception:  # a file we cannot read is one we cannot follow
            continue

        for dll in imported:
            low = dll.lower()
            if low in beside and low not in needed:
                needed[low] = beside[low]
                queue.append(beside[low])

    return [needed[name] for name in sorted(needed)]


def collect_for_build(
    root: Optional[str] = None,
    languages: Tuple[str, ...] = LANGUAGES,
) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """(binaries, datas) for the spec, in PyInstaller's (source, folder) form.

    Returns two empty lists when no Tesseract is installed, so a build on a
    machine without it still succeeds — the exe then behaves exactly as every
    build before this one did, and says so through the OCR status.
    """
    found = installation(root)
    if not found:
        return [], []

    binaries = [(os.path.join(found, BINARY_NAME), BUNDLE_DIR)]
    binaries += [(path, BUNDLE_DIR) for path in required_libraries(found)]

    datas = []
    for language in languages:
        data = os.path.join(found, "tessdata", f"{language}.traineddata")
        if os.path.isfile(data):
            datas.append((data, TESSDATA_DIR))

    for name in LICENCE_FILES:
        licence = os.path.join(found, "doc", name)
        if os.path.isfile(licence):
            datas.append((licence, DOC_DIR))

    return binaries, datas
