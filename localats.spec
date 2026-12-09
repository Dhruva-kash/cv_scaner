# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Local ATS.

Build with:  python -m PyInstaller localats.spec --noconfirm
"""
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

block_cipher = None
ROOT = os.path.abspath(".")

# The OCR module decides what a bundled Tesseract consists of and where it
# goes, so the build and the resolver cannot drift apart.
sys.path.insert(0, ROOT)
from backend.services.ocr import bundle as tesseract_bundle

tesseract_binaries, tesseract_datas = tesseract_bundle.collect_for_build()
if tesseract_binaries:
    print(
        f"  tesseract: bundling {len(tesseract_binaries)} binaries and "
        f"{len(tesseract_datas)} data files from {tesseract_bundle.installation()}"
    )
else:
    print("  tesseract: none installed on this machine - building without it")

# Frontend assets — bundled inside the exe, served at runtime
frontend_datas = []
frontend_dir = os.path.join(ROOT, "frontend")
for dirpath, dirnames, filenames in os.walk(frontend_dir):
    for f in filenames:
        src = os.path.join(dirpath, f)
        dst = os.path.relpath(dirpath, ROOT)
        frontend_datas.append((src, dst))

# Collect native binaries and data from packages that need them
extra_datas = []
extra_binaries = []

# PyMuPDF / fitz — needs its native DLLs
extra_datas += collect_data_files("fitz")
extra_datas += collect_data_files("pymupdf")
extra_binaries += collect_dynamic_libs("pymupdf")

# python-docx — needs its templates and XML schema data
extra_datas += collect_data_files("docx")

# openpyxl — needs its XML templates
extra_datas += collect_data_files("openpyxl")

# rapidfuzz — native extensions
extra_binaries += collect_dynamic_libs("rapidfuzz")

# Pydantic core — native extension
extra_binaries += collect_dynamic_libs("pydantic_core")
extra_datas += collect_data_files("pydantic")

# Collect ALL submodules to avoid missing imports
all_hidden = []
for pkg in [
    "uvicorn", "fastapi", "starlette",
    "sqlalchemy.dialects", "sqlalchemy.pool", "sqlalchemy.orm",
    "pydantic", "pydantic._internal",
    "httpx", "httpcore", "anyio", "anyio._backends",
    "fitz", "pymupdf",
    "docx", "docx.opc", "docx.oxml",
    "openpyxl",
    "rapidfuzz",
    "PIL",
]:
    all_hidden += collect_submodules(pkg)

# Add explicit imports for things collect_submodules might miss
all_hidden += [
    "h11",
    "sniffio",
    "multipart", "multipart.multipart",
    "psutil",
    "dotenv",
    # All backend modules
    "backend", "backend.main",
    "backend.core", "backend.core.config", "backend.core.hardware",
    "backend.core.logging_config", "backend.core.ports", "backend.core.power",
    "backend.core.security",
    "backend.api", "backend.api.schemas",
    "backend.api.routes_system", "backend.api.routes_candidates",
    "backend.api.routes_dashboard", "backend.api.routes_jobs",
    "backend.api.routes_processing",
    "backend.database", "backend.database.session",
    "backend.models", "backend.models.entities",
    "backend.schemas", "backend.schemas.cv", "backend.schemas.jd",
    "backend.prompts", "backend.prompts.cv_extraction",
    "backend.prompts.jd_extraction", "backend.prompts.candidate_summary",
    "backend.prompts.cover_letter", "backend.prompts.nl_search",
    "backend.prompts.cv_review",
    "backend.services",
    "backend.services.llm", "backend.services.llm.base",
    "backend.services.llm.factory", "backend.services.llm.catalogue",
    "backend.services.llm.ollama", "backend.services.llm.openai_compat",
    "backend.services.llm.json_utils", "backend.services.llm.pulls",
    "backend.services.cv_parser", "backend.services.cv_parser.base",
    "backend.services.cv_parser.classify", "backend.services.cv_parser.dispatcher",
    "backend.services.cv_parser.pdf_parser", "backend.services.cv_parser.docx_parser",
    "backend.services.cv_parser.text_parser", "backend.services.cv_parser.image_parser",
    "backend.services.ocr", "backend.services.ocr.engine",
    "backend.services.ocr.bundle",
    "backend.services.extraction", "backend.services.extraction.pipeline",
    "backend.services.extraction.cover_letters",
    "backend.services.extraction.review",
    "backend.services.ats", "backend.services.ats.scoring",
    "backend.services.ats.analytics",
    "backend.services.matching", "backend.services.matching.service",
    "backend.services.matching.search", "backend.services.matching.candidate_service",
    "backend.services.normalization", "backend.services.normalization.dates",
    "backend.services.normalization.education", "backend.services.normalization.seniority",
    "backend.services.normalization.skills", "backend.services.normalization.validators",
    "backend.services.duplicate_detection", "backend.services.duplicate_detection.detector",
    "backend.services.excel", "backend.services.excel.builder",
    "backend.services.excel.export_service", "backend.services.excel.compare_export",
    "backend.services.batch", "backend.services.batch.runner",
    "backend.services.batch.watcher",
]

a = Analysis(
    ["launcher.py"],
    pathex=[ROOT],
    binaries=extra_binaries + tesseract_binaries,
    datas=frontend_datas + extra_datas + tesseract_datas,
    hiddenimports=list(set(all_hidden)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest", "tkinter", "matplotlib", "scipy",
        "numpy", "pandas", "IPython", "notebook",
        # Reading PE import tables is how the build works out which Tesseract
        # DLLs to carry. That happens here, during the build. The module that
        # does it ships (the resolver lives in the same file) and its import of
        # pefile is inside a function, but PyInstaller reads function bodies
        # too and would otherwise put a build tool in an end user's exe.
        # Excluding it affects the bundle only, not this build.
        "pefile",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="LocalATS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    # UPX is not installed on the build machine, so this is a safeguard rather
    # than a fix: compressing the MinGW runtime DLLs Tesseract is built against
    # is a known way to produce a binary that loads and then crashes.
    upx_exclude=[os.path.basename(src) for src, _ in tesseract_binaries],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
