"""Local OCR for scanned CVs (requirement 7).

Tesseract via pytesseract is the default because it installs cleanly on Windows
and runs entirely offline. PaddleOCR is supported when present. When neither is
installed, the OCR engine built into Windows 10 and 11 is used, so a scan can
still be read on a PC where nothing extra was installed. A missing engine
degrades to a clear warning on the affected CV rather than failing the batch.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from typing import List, Optional

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.services.ocr import bundle

logger = get_logger(__name__)


@dataclass
class OCRResult:
    text: str
    engine: str
    pages_processed: int = 0
    warnings: List[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.warnings is None:
            self.warnings = []


class OCRUnavailableError(RuntimeError):
    """No local OCR engine is installed or configured."""


_tesseract_checked = False
_tesseract_available = False
# Which copy was chosen - reported, so "OCR works" can be told apart from
# "OCR works because this machine happens to have Tesseract installed".
_tesseract_source = "none"


def _resolve_tesseract() -> bool:
    """Locate the tesseract binary once and configure pytesseract."""
    global _tesseract_checked, _tesseract_available, _tesseract_source
    if _tesseract_checked:
        return _tesseract_available

    _tesseract_checked = True
    settings = get_settings().ocr
    try:
        import pytesseract
    except ImportError:
        logger.info("pytesseract is not installed; OCR is unavailable.")
        _tesseract_available = False
        return False

    # An explicit setting wins over everything: someone who names a binary in
    # .env wants that one. Then the copy carried inside the exe, so a scan is
    # readable on a PC where nothing was installed. Only then the machine's own.
    binary = settings.tesseract_cmd.strip()
    source = "configured"

    if not binary:
        bundled = bundle.bundled_binary()
        if bundled:
            binary, source = bundled, "bundled"

    if not binary:
        binary = shutil.which("tesseract")
        source = "on PATH"

    if not binary:
        # Standard Windows install locations, checked before giving up.
        for candidate in (
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ):
            if os.path.exists(candidate):
                binary, source = candidate, "installed"
                break

    if not binary:
        logger.info("Tesseract binary not found; scanned PDFs cannot be read.")
        _tesseract_available = False
        return False

    # The bundled copy has its language data beside it and nowhere a stock
    # Tesseract would look, so it has to be told. An existing setting is left
    # alone: that is someone pointing at their own data on purpose.
    if source == "bundled" and not os.environ.get("TESSDATA_PREFIX"):
        tessdata = bundle.bundled_tessdata()
        if tessdata:
            os.environ["TESSDATA_PREFIX"] = tessdata

    pytesseract.pytesseract.tesseract_cmd = binary
    try:
        version = pytesseract.get_tesseract_version()
        logger.info("Tesseract %s ready at %s (%s)", version, binary, source)
        _tesseract_available = True
        _tesseract_source = source
    except Exception as exc:  # pytesseract raises several unrelated types here
        logger.info("Tesseract found at %s but is not runnable: %s", binary, exc)
        _tesseract_available = False
    return _tesseract_available


def _paddle_available() -> bool:
    try:
        import paddleocr  # noqa: F401
    except ImportError:
        return False
    return True


# Windows.Media.Ocr, driven through PowerShell so no Python package is needed.
# Reads every image path in ATS_OCR_FILES and prints each page's lines after a
# marker. Exits 3 when Windows has no OCR language installed.
_WINDOWS_OCR_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await($operation, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.Wait(-1) | Out-Null
    $task.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($engine -eq $null) {
    $language = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Select-Object -First 1
    if ($language -ne $null) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language) }
}
if ($engine -eq $null) { exit 3 }
foreach ($path in ($env:ATS_OCR_FILES | ConvertFrom-Json)) {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    Write-Output '@@PAGE@@'
    foreach ($line in $result.Lines) { Write-Output $line.Text }
    $stream.Dispose()
}
"""
_PAGE_MARKER = "@@PAGE@@"

_windows_checked = False
_windows_available = False


def _run_windows_ocr(paths: List[str], timeout: float) -> "subprocess.CompletedProcess[bytes]":
    powershell = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe"
    )
    # The script is passed readable, not with -EncodedCommand: security tools
    # treat an encoded command from an unsigned program as a warning sign.
    # Execution policy does not apply to -Command, so none is overridden.
    return subprocess.run(
        [powershell if os.path.exists(powershell) else "powershell", "-NoProfile", "-NonInteractive",
         "-Command", _WINDOWS_OCR_SCRIPT],
        capture_output=True,
        timeout=timeout,
        env={**os.environ, "ATS_OCR_FILES": json.dumps(paths)},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _windows_ocr_available() -> bool:
    """True on Windows 10/11 with at least one OCR language, checked once."""
    global _windows_checked, _windows_available
    if _windows_checked:
        return _windows_available
    _windows_checked = True
    if platform.system() != "Windows":
        return False
    try:
        _windows_available = _run_windows_ocr([], timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("Windows OCR could not be started: %s", exc)
        _windows_available = False
    if not _windows_available:
        logger.info("Windows OCR is unavailable (no OCR language installed?).")
    return _windows_available


def ocr_availability() -> dict:
    """Report which engines this machine can actually use."""
    settings = get_settings().ocr
    tesseract = _resolve_tesseract()
    paddle = _paddle_available()
    windows = _windows_ocr_available()
    return {
        "enabled": settings.enabled,
        "configured_engine": settings.engine,
        "tesseract_available": tesseract,
        "tesseract_source": _tesseract_source,
        "paddleocr_available": paddle,
        "windows_available": windows,
        "any_available": tesseract or paddle or windows,
        "language": settings.language,
        "install_hint": (
            "Tesseract is carried inside the program; nothing needs installing."
            if _tesseract_source == "bundled"
            else (
                "Install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki, "
                "then set TESSERACT_CMD in .env if it is not on PATH. On Windows, adding an OCR "
                "language in Settings > Time & language > Language also works."
            )
        ),
    }


def ocr_images(images: List["object"], engine: Optional[str] = None) -> OCRResult:
    """Run OCR over a list of PIL images.

    Raises ``OCRUnavailableError`` when no engine can run, so the caller can flag
    the CV for manual review instead of storing empty text.
    """
    settings = get_settings().ocr
    chosen = (engine or settings.engine).strip().lower()

    if chosen == "windows" and _windows_ocr_available():
        return _ocr_windows(images)
    if chosen == "paddleocr" and _paddle_available():
        return _ocr_paddle(images)
    if _resolve_tesseract():
        return _ocr_tesseract(images)
    if _paddle_available():
        return _ocr_paddle(images)
    if _windows_ocr_available():
        return _ocr_windows(images)

    raise OCRUnavailableError(
        "No local OCR engine is available. Install Tesseract and set TESSERACT_CMD, "
        "or install paddleocr, then reprocess this CV."
    )


def _ocr_windows(images: List["object"]) -> OCRResult:
    """OCR with the engine built into Windows: one PowerShell call for all pages."""
    with tempfile.TemporaryDirectory(prefix="ats-ocr-") as folder:
        paths = []
        for index, image in enumerate(images):
            path = os.path.join(folder, f"page-{index + 1}.png")
            image.save(path, "PNG")
            paths.append(path)
        try:
            proc = _run_windows_ocr(paths, timeout=60 + 30 * len(paths))
        except (OSError, subprocess.SubprocessError) as exc:
            raise OCRUnavailableError(f"Windows OCR could not run: {exc}") from exc

    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:] or [""]
        raise OCRUnavailableError(f"Windows OCR failed (exit code {proc.returncode}). {detail[0][:200]}".strip())

    pages = proc.stdout.decode("utf-8", errors="replace").split(_PAGE_MARKER)[1:]
    chunks = ["\n".join(line.rstrip() for line in page.strip().splitlines()) for page in pages]
    warnings = [f"OCR found no text on page {i + 1}." for i, chunk in enumerate(chunks) if not chunk.strip()]
    return OCRResult(
        text="\n\n".join(c for c in chunks if c.strip()),
        engine="windows",
        pages_processed=len(images),
        warnings=warnings,
    )


def _ocr_tesseract(images: List["object"]) -> OCRResult:
    import pytesseract

    settings = get_settings().ocr
    chunks: List[str] = []
    warnings: List[str] = []
    for index, image in enumerate(images):
        try:
            # PSM 3 is full automatic page segmentation, correct for CV layouts.
            chunks.append(
                pytesseract.image_to_string(image, lang=settings.language, config="--psm 3")
            )
        except Exception as exc:
            warnings.append(f"OCR failed on page {index + 1}: {exc}")
    return OCRResult(
        text="\n\n".join(c for c in chunks if c.strip()),
        engine="tesseract",
        pages_processed=len(images),
        warnings=warnings,
    )


_paddle_instance = None


def _ocr_paddle(images: List["object"]) -> OCRResult:
    global _paddle_instance
    import numpy as np
    from paddleocr import PaddleOCR

    settings = get_settings().ocr
    if _paddle_instance is None:
        lang = "en" if settings.language.startswith("eng") else settings.language
        _paddle_instance = PaddleOCR(use_angle_cls=True, lang=lang, show_log=False)

    chunks: List[str] = []
    warnings: List[str] = []
    for index, image in enumerate(images):
        try:
            result = _paddle_instance.ocr(np.array(image), cls=True)
            lines = [
                entry[1][0]
                for block in (result or [])
                if block
                for entry in block
                if entry and len(entry) > 1
            ]
            chunks.append("\n".join(lines))
        except Exception as exc:
            warnings.append(f"OCR failed on page {index + 1}: {exc}")

    return OCRResult(
        text="\n\n".join(c for c in chunks if c.strip()),
        engine="paddleocr",
        pages_processed=len(images),
        warnings=warnings,
    )
