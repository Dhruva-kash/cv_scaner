"""FastAPI application entry point.

Binds to 127.0.0.1 by default. Nothing in this application sends candidate data
anywhere: the only outbound connection is to the local inference server named in
the settings.
"""
from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api import (
    routes_candidates,
    routes_dashboard,
    routes_jobs,
    routes_processing,
    routes_system,
)
from backend.core.config import BASE_DIR, BUNDLE_DIR, get_settings
from backend.core.logging_config import configure_logging, get_logger
from backend.core.ports import browse_url, reserve_port
from backend.database.session import init_db

logger = get_logger(__name__)

FRONTEND_DIR = BUNDLE_DIR / "frontend"

# Actual bound port, which can differ from the configured one if it was in use.
RESOLVED_PORT: int | None = (
    int(os.environ["ATS_RESOLVED_PORT"]) if os.environ.get("ATS_RESOLVED_PORT", "").isdigit() else None
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings = get_settings()
    init_db()

    # A run belongs to the process that started it. One left open by a close or
    # a crash would show as a run in progress that nothing is working on. The
    # files it never reached are picked up again further down, once the model
    # server has been checked.
    unfinished: List[str] = []
    try:
        from backend.services.batch.runner import release_orphaned_jobs

        unfinished = release_orphaned_jobs()
        if unfinished:
            logger.info(
                "The last run was interrupted with %d file(s) unread; closing it and picking "
                "them up again.",
                len(unfinished),
            )
    except Exception as exc:  # noqa: BLE001 - startup must not fail on this
        logger.warning("Could not close the previous processing run: %s", exc)

    # Data stored by an earlier release, brought up to this one's rules. Only
    # when they have actually changed: on an unchanged database this does
    # nothing and reads nothing, where it used to re-derive every candidate on
    # every launch. backend/services/maintenance.py explains the versioning.
    try:
        from backend.database.session import session_scope
        from backend.services.maintenance import run_startup_maintenance

        with session_scope() as session:
            run_startup_maintenance(session)
    except Exception as exc:  # noqa: BLE001 - startup must not fail on this
        logger.warning("Could not run the startup maintenance passes: %s", exc)

    # A cover letter read before its CV belongs to a candidate who exists now.
    # Unlike the passes above this is about files that arrived in some order,
    # not about rules, so it is looked at every time; it costs one query when
    # there is nothing waiting, and never calls the model.
    try:
        from backend.database.session import session_scope
        from backend.services.extraction.cover_letters import attach_pending_letters

        with session_scope() as session:
            attached = attach_pending_letters(session)
        if attached:
            logger.info(
                "Attached %d cover letter(s) to the candidate they belong to: %s",
                len(attached), ", ".join(f"{a['filename']} -> {a['candidate_code']}" for a in attached),
            )
    except Exception as exc:  # noqa: BLE001 - startup must not fail on this
        logger.warning("Could not attach waiting cover letters: %s", exc)

    logger.info("=" * 72)
    logger.info("%s v%s", settings.app_name, settings.version)
    logger.info("Database : %s", settings.storage.database_path)
    logger.info("CV folder: %s", settings.storage.cv_directory)
    logger.info("Exports  : %s", settings.storage.export_directory)
    logger.info("LLM      : %s @ %s (%s)", settings.llm.model, settings.llm.base_url, settings.llm.provider)

    # A missing model server is not fatal: the recruiter can still browse
    # existing candidates, rescore, filter and export.
    try:
        from backend.services.llm.factory import health_check

        status = health_check()
        if status.available and status.model_present:
            logger.info("Model server reachable and '%s' is loaded.", status.model)
        elif status.available:
            logger.warning("Model server reachable but: %s", status.detail)
        else:
            logger.warning("Model server unreachable: %s", status.detail)

        # Closing the window mid-run should cost the file being read, nothing
        # more. With a model to read them, the rest of the pile carries on by
        # itself; without one, they wait on the Processing panel for Retry.
        if unfinished and status.available and status.model_present is not False:
            from pathlib import Path as _Path

            from backend.services.batch import runner

            waiting = [path for path in unfinished if _Path(path).exists()]
            if waiting:
                job = runner.start_files(waiting, label="(resumed)")
                logger.info(
                    "Resumed the interrupted run: %d file(s) queued as job %d.",
                    len(waiting), job["job_id"],
                )
    except Exception as exc:  # noqa: BLE001 - startup must not fail on this
        logger.warning("Could not check the model server: %s", exc)

    # Auto-sync folders are persisted, so watching resumes after a restart.
    try:
        from backend.services.batch import watcher

        if watcher.start():
            logger.info("Folder auto-sync resumed for the saved watched folders.")
    except Exception as exc:  # noqa: BLE001 - never block startup on this
        logger.warning("Could not resume folder auto-sync: %s", exc)

    # RESOLVED_PORT is set by run() when the configured port was already taken.
    logger.info("Open %s", browse_url(settings.host, RESOLVED_PORT or settings.port))
    logger.info("=" * 72)
    yield
    logger.info("Shutting down.")


app = FastAPI(
    title="Local ATS - AI CV Screening",
    description=(
        "Local-first CV screening. CVs, extracted data, the database and model "
        "inference all stay on this machine."
    ),
    version=get_settings().version,
    lifespan=lifespan,
)

def _frozen() -> bool:
    """True in the packaged build, where no development origin is legitimate."""
    return getattr(sys, "frozen", False)


# This machine, by every name it answers to.
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "[::1]")
# Where a separate frontend dev server would run. A development convenience
# with no business in a build handed to a recruiter.
_DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000")


def allowed_hosts(frozen: bool) -> List[str]:
    """The Host headers this application will answer.

    Binding to 127.0.0.1 does not decide who may talk to the server. A page on
    any website can ask the browser to resolve a name it owns to 127.0.0.1 and
    then address this API as its own origin - DNS rebinding - and there is no
    login in the way. The Host header is the part of such a request the
    attacker cannot forge away, because the browser sets it from the name in
    the URL, so it is what gives the attempt away.

    "testserver" is what Starlette's own test client sends, and is accepted
    outside the packaged build only.
    """
    hosts = list(_LOCAL_HOSTS)
    if not frozen:
        hosts.append("testserver")
    return hosts


def cors_origins(frozen: bool) -> List[str]:
    """Origins allowed to call the API from a browser: none once packaged."""
    return [] if frozen else list(_DEV_ORIGINS)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts(_frozen()))

# The UI is served from the same origin, so CORS is only needed if someone
# points a separate frontend dev server at this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(_frozen()),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Inline styles are allowed because the interface writes 161 of them into the
# markup it builds; scripts are not, which is where injected CV text could do
# real harm. Nothing is loaded from the network, so everything else is 'self'.
_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


@app.middleware("http")
async def _add_security_headers(request: Request, call_next):
    """Headers that cost nothing and close off whole classes of mistake."""
    response = await call_next(request)
    for header, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    return response

app.include_router(routes_system.router)
app.include_router(routes_processing.router)
app.include_router(routes_processing.watch_router)
app.include_router(routes_jobs.router)
app.include_router(routes_candidates.router)
app.include_router(routes_candidates.duplicates_router)
app.include_router(routes_candidates.filters_router)
app.include_router(routes_dashboard.router)
app.include_router(routes_dashboard.exports_router)


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
    """Return a readable message instead of a bare 500.

    The exception text can carry file paths, so the response says what failed
    without echoing internals to the page.
    """
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": (
                "Something went wrong handling that request. "
                "Check the application log for the full error."
            ),
            "path": request.url.path,
            "error_type": type(exc).__name__,
        },
    )


@app.get("/api", include_in_schema=False)
def api_index() -> Dict[str, Any]:
    settings = get_settings()
    return {
        "app": settings.app_name,
        "version": settings.version,
        "docs": "/docs",
        "endpoints": {
            "system": "/api/system/health, /api/system/hardware, /api/system/llm, /api/system/settings",
            "processing": "/api/processing/scan, /api/processing/start, /api/processing/jobs",
            "jobs": "/api/jobs",
            "candidates": "/api/candidates/search, /api/candidates/{id}",
            "dashboard": "/api/dashboard",
            "exports": "/api/exports",
            "duplicates": "/api/duplicates",
        },
    }


class NoCacheStaticFiles(StaticFiles):
    """Serve the SPA without browser caching.

    The assets are on the same machine, so caching saves nothing, while a stale
    script after an update produces bugs that look like application faults.
    """

    async def get_response(self, path: str, scope):  # type: ignore[override]
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response


if FRONTEND_DIR.exists():
    app.mount("/static", NoCacheStaticFiles(directory=str(FRONTEND_DIR)), name="static")

    def _build_token() -> str:
        """Change whenever any frontend file changes.

        Stamped into the asset URLs so an updated build is never served from a
        browser cache. Uses the newest modification time across the frontend,
        which changes on every edit without needing a manual version bump.
        """
        newest = 0.0
        for candidate in FRONTEND_DIR.rglob("*"):
            if candidate.is_file():
                try:
                    newest = max(newest, candidate.stat().st_mtime)
                except OSError:
                    continue
        return f"{get_settings().version}-{int(newest)}"

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(
            html.replace("__BUILD__", _build_token()),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        icon = FRONTEND_DIR / "favicon.svg"
        if icon.exists():
            return FileResponse(str(icon), media_type="image/svg+xml")
        return FileResponse(str(FRONTEND_DIR / "index.html"))


def run() -> None:
    import uvicorn

    global RESOLVED_PORT
    settings = get_settings()
    reservation = reserve_port(settings.host, settings.port)
    if reservation.moved:
        logger.warning(
            "Port %d on %s is already in use%s. Using port %d instead: %s",
            settings.port,
            settings.host,
            f" by {reservation.preferred_owner}" if reservation.preferred_owner else "",
            reservation.port,
            browse_url(settings.host, reservation.port),
        )
    RESOLVED_PORT = reservation.port
    os.environ["ATS_RESOLVED_PORT"] = str(reservation.port)
    server = uvicorn.Server(
        uvicorn.Config(
            "backend.main:app",
            host=settings.host,
            port=reservation.port,
            reload=False,
            log_level=settings.log_level.lower(),
        )
    )
    try:
        server.run(sockets=[reservation.sock])
    except KeyboardInterrupt:
        pass
    if not server.started:
        raise SystemExit(3)  # uvicorn.run's exit code for a failed startup


if __name__ == "__main__":
    run()
