"""System routes: health, hardware diagnostics, LLM status and settings."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from backend.core.config import get_settings, update_settings
from backend.core.hardware import hardware_report
from backend.core.logging_config import get_logger
from backend.api.schemas import (
    ApiMessage,
    ModelPullRequest,
    ModelTierRequest,
    ModelUseRequest,
    SettingsUpdateRequest,
    ShutdownRequest,
)

router = APIRouter(prefix="/api/system", tags=["system"])
logger = get_logger(__name__)


@router.get("/health")
def health() -> Dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.version,
        "extraction_version": settings.extraction_version,
        "local_only": True,
    }


@router.get("/hardware")
def hardware() -> Dict[str, Any]:
    """Detected hardware and an honest local-model recommendation."""
    return hardware_report()


def _stop_soon(delay: float = 0.6) -> None:
    """End the process once the reply to the browser has gone out.

    A hard exit rather than a graceful server shutdown: every CV is committed
    as it finishes, so there is no work in memory to lose, and a frozen
    single-file build has no supervisor to hand a signal to.
    """
    import os
    import threading

    threading.Timer(delay, lambda: os._exit(0)).start()


@router.post("/shutdown")
def shutdown(request: ShutdownRequest) -> ApiMessage:
    """Stop the application, which otherwise keeps running in the background."""
    from backend.services.batch import runner

    if not request.confirm:
        raise HTTPException(status_code=400, detail="Stopping was not confirmed.")

    running = runner.running_job_ids()
    if running and not request.force:
        raise HTTPException(
            status_code=409,
            detail=(
                "CVs are being read right now. Stopping puts the CV in progress back in the "
                "queue; the rest carry on when you start the application again."
            ),
        )
    for job_id in running:
        runner.cancel_job(job_id)

    logger.info("Shutdown requested from the browser; stopping.")
    _stop_soon()
    return ApiMessage(
        ok=True,
        message=(
            "Local ATS is stopping. This page will stop responding; start the application "
            "again to come back."
        ),
    )


@router.get("/llm")
def llm_status() -> Dict[str, Any]:
    """Reachability of the configured inference server."""
    from backend.services.llm.factory import get_provider

    provider = get_provider()
    status = provider.health_check()
    payload = {
        "available": status.available,
        "provider": status.provider,
        "base_url": status.base_url,
        "model": status.model,
        "model_present": status.model_present,
        "models_available": status.models_available,
        "detail": status.detail,
        "latency_ms": status.latency_ms,
        "supports_json_schema": status.supports_json_schema,
    }

    if hasattr(provider, "list_local_models"):
        try:
            payload["installed_models"] = [
                {
                    "name": m.get("name"),
                    "size_gb": round(m.get("size", 0) / (1024 ** 3), 2),
                    "parameter_size": (m.get("details") or {}).get("parameter_size"),
                    "quantization": (m.get("details") or {}).get("quantization_level"),
                }
                for m in provider.list_local_models()  # type: ignore[attr-defined]
            ]
        except Exception:  # noqa: BLE001 - listing is a convenience only
            payload["installed_models"] = []

    return payload


@router.get("/ocr")
def ocr_status() -> Dict[str, Any]:
    from backend.services.ocr.engine import ocr_availability

    return ocr_availability()


@router.get("/settings")
def read_settings() -> Dict[str, Any]:
    settings = get_settings()
    data = settings.model_dump()
    # The key is not a secret for a local server, but there is no reason to
    # echo it back into the browser.
    data["llm"]["api_key"] = "***"
    data["weights_total"] = settings.ats.weights.total()
    return data


@router.put("/settings")
def write_settings(request: SettingsUpdateRequest) -> Dict[str, Any]:
    patch = {k: v for k, v in request.model_dump(exclude_none=True).items()}
    if not patch:
        raise HTTPException(status_code=400, detail="No settings were supplied.")

    if "llm" in patch and patch["llm"].get("api_key") == "***":
        patch["llm"].pop("api_key")

    try:
        settings = update_settings(patch)
    except Exception as exc:  # noqa: BLE001 - surface validation errors verbatim
        raise HTTPException(status_code=400, detail=f"Settings rejected: {exc}") from exc

    # Force the provider to be rebuilt against the new connection details.
    from backend.services.llm.factory import reset_provider

    reset_provider()

    changed_sections = sorted(patch.keys())
    logger.info("Settings updated: %s", ", ".join(changed_sections))

    data = settings.model_dump()
    data["llm"]["api_key"] = "***"
    data["weights_total"] = settings.ats.weights.total()
    return {
        "ok": True,
        "changed": changed_sections,
        "settings": data,
        "note": _settings_note(patch),
    }


def _settings_note(patch: Dict[str, Any]) -> str:
    """What a change means for work already under way."""
    if "ats" in patch:
        return (
            "Scoring weights and thresholds take effect on the next recalculation. "
            "Use Recalculate Scores to apply them without re-reading any CV."
        )
    if "llm" in patch:
        from backend.services.batch import runner

        if runner.running_job_ids():
            return (
                "A batch is running. The CV being read finishes on the previous model; "
                "the files after it use the new settings."
            )
    return ""


@router.post("/settings/reset")
def reset_settings() -> ApiMessage:
    """Discard runtime overrides and fall back to .env plus defaults."""
    from backend.core.config import RUNTIME_SETTINGS_FILE, reset_settings_cache
    from backend.services.llm.factory import reset_provider

    if RUNTIME_SETTINGS_FILE.exists():
        RUNTIME_SETTINGS_FILE.unlink()
    reset_settings_cache()
    reset_provider()
    return ApiMessage(ok=True, message="Settings reset to the values in .env.")


@router.get("/statuses")
def candidate_statuses() -> Dict[str, Any]:
    return {"statuses": get_settings().statuses}


# ---------------------------------------------------------------------------
# Model tiers
# ---------------------------------------------------------------------------

@router.get("/models")
def model_tiers() -> Dict[str, Any]:
    """The three selectable quality tiers and what this machine can run."""
    from backend.services.llm.catalogue import catalogue

    return catalogue()


@router.post("/models/select")
def choose_model_tier(request: ModelTierRequest) -> Dict[str, Any]:
    """Switch the active model to the one behind a tier."""
    from backend.services.llm.catalogue import catalogue, select_tier

    try:
        result = select_tier(request.tier)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    result["catalogue"] = catalogue()
    return result


@router.post("/models/pull")
def pull_model(request: ModelPullRequest) -> Dict[str, Any]:
    """Start downloading a model from Ollama's registry in the background.

    Returns at once; poll ``GET /api/system/models/pull`` for progress. Works
    whenever the configured server is Ollama, whichever provider type is set.
    """
    from backend.services.llm.pulls import start_pull

    try:
        job = start_pull(request.model, use_when_done=request.use_when_done)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return job.to_dict()


@router.post("/models/use")
def use_installed_model(request: ModelUseRequest) -> Dict[str, Any]:
    """Switch to a model that is already installed, by its exact name."""
    from backend.services.llm.catalogue import _installed_models, _matches, catalogue
    from backend.services.llm.pulls import use_model, validate_model_name

    try:
        name = validate_model_name(request.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    installed = next((m for m in _installed_models() if _matches(name, m)), None)
    if installed is None:
        raise HTTPException(
            status_code=400,
            detail=f"{name} is not installed yet. Use its Download button first.",
        )
    use_model(installed)
    return {
        "model": installed,
        "message": f"Now using {installed}. CVs already processed keep their results; reprocess one to redo it.",
        "catalogue": catalogue(),
    }


@router.get("/models/pull")
def pull_progress() -> Dict[str, Any]:
    """Progress of every model download started since the application started."""
    from backend.services.llm.pulls import list_pulls

    return {"pulls": list_pulls()}
