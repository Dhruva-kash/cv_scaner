"""Model downloads that run in the background and report progress.

A model of several gigabytes takes longer to download than any browser request
should wait, so the Settings page starts a download here and polls for progress.
The download carries on if the page is closed; it stops if the application does,
and resumes from where it stopped the next time it is started.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from backend.core.logging_config import get_logger
from backend.core.power import keep_awake

logger = get_logger(__name__)

# "qwen3:8b", "library/qwen3:8b", "hf.co/org/repo:Q4_K_M"
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,200}(?::[A-Za-z0-9._\-]{1,100})?$")

_STATUS_TEXT = {
    "pulling manifest": "Contacting the model registry…",
    "verifying sha256 digest": "Checking the downloaded files…",
    "writing manifest": "Finishing the install…",
    "success": "Installed",
}


@dataclass
class PullJob:
    model: str
    state: str = "running"  # running | success | error
    status: str = "Starting the download…"
    error: Optional[str] = None
    # Switch the application to this model once it is installed.
    use_when_done: bool = False
    in_use: bool = False
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    # Ollama reports each file of the model separately; the total is their sum.
    layers: Dict[str, List[int]] = field(default_factory=dict)

    @property
    def completed(self) -> int:
        return sum(done for done, _ in self.layers.values())

    @property
    def total(self) -> int:
        return sum(size for _, size in self.layers.values())

    def to_dict(self) -> Dict[str, Any]:
        total = self.total
        return {
            "model": self.model,
            "state": self.state,
            "status": self.status,
            "error": self.error,
            "use_when_done": self.use_when_done,
            "in_use": self.in_use,
            "completed": self.completed,
            "total": total,
            "percent": round(self.completed * 100.0 / total, 1) if total else None,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


_jobs: Dict[str, PullJob] = {}
_lock = threading.Lock()


def validate_model_name(model: str) -> str:
    """Return a clean model name, accepting a pasted 'ollama pull <name>' command."""
    name = (model or "").strip()
    if name.lower().startswith("ollama pull "):
        name = name[len("ollama pull "):].strip()
    if not _MODEL_NAME_RE.match(name):
        raise ValueError(f"'{model}' is not a model name. Use a name such as qwen3:8b.")
    return name


def start_pull(model: str, *, use_when_done: bool = False) -> PullJob:
    """Start downloading ``model``, or return the download already in progress.

    With ``use_when_done`` the application switches to the model as soon as it
    is installed, so "Download and use" is one click. Raises ``ValueError`` for
    a bad name, or when the configured server is not a reachable Ollama, so the
    page can say so at once rather than via a failed job.
    """
    from backend.core.config import get_settings
    from backend.services.llm.ollama import OllamaProvider

    name = validate_model_name(model)
    with _lock:
        running = _jobs.get(name)
        if running is not None and running.state == "running":
            running.use_when_done = running.use_when_done or use_when_done
            return running

    settings = get_settings().llm
    provider = OllamaProvider(settings)
    try:
        if provider.server_version() is None:
            raise ValueError(
                f"No Ollama server answered at {provider.native_root}. Downloading from this page "
                "needs Ollama; start it, or install the model with your own server's tools."
            )
    finally:
        provider.close()

    with _lock:
        running = _jobs.get(name)
        if running is not None and running.state == "running":
            running.use_when_done = running.use_when_done or use_when_done
            return running
        job = PullJob(model=name, use_when_done=use_when_done)
        _jobs[name] = job
    threading.Thread(target=_run, args=(job, settings), name=f"model-pull-{name}", daemon=True).start()
    logger.info("Started downloading model %s", name)
    return job


def use_model(model: str) -> str:
    """Point the application at ``model`` from now on. Returns the model name."""
    from backend.core.config import update_settings
    from backend.services.llm.factory import reset_provider

    name = validate_model_name(model)
    update_settings({"llm": {"model": name}})
    reset_provider()
    logger.info("Model switched to %s", name)
    return name


def list_pulls() -> List[Dict[str, Any]]:
    """Every download started since the application started, newest first."""
    with _lock:
        jobs = sorted(_jobs.values(), key=lambda job: job.started_at, reverse=True)
        return [job.to_dict() for job in jobs]


def _record(job: PullJob, event: Dict[str, Any]) -> None:
    status = str(event.get("status") or "")
    with _lock:
        digest = event.get("digest")
        if digest and event.get("total"):
            job.layers[str(digest)] = [int(event.get("completed") or 0), int(event["total"])]
        if status.startswith("pulling ") and status != "pulling manifest":
            job.status = "Downloading…"
        else:
            job.status = _STATUS_TEXT.get(status, status or job.status)


def _run(job: PullJob, settings: Any) -> None:
    from backend.services.llm.ollama import OllamaProvider

    provider = OllamaProvider(settings)
    try:
        # Nine to eighteen gigabytes is a long wait on the network, and an
        # idle-sleep timer counts it as activity no more than it counts reading
        # a CV. Someone setting the application up and leaving it to download
        # should come back to an installed model.
        with keep_awake(f"Local ATS is downloading the model {job.model}"):
            provider.pull_model(job.model, on_progress=lambda event: _record(job, event))
    except Exception as exc:  # noqa: BLE001 - reported to the page, never raised
        with _lock:
            job.state, job.error = "error", str(exc)
        logger.warning("Download of model %s failed: %s", job.model, exc)
    else:
        with _lock:
            for layer in job.layers.values():
                layer[0] = layer[1]
            switch = job.use_when_done
        logger.info("Model %s downloaded and installed", job.model)
        status = "Installed"
        if switch:
            try:
                use_model(job.model)
                status = "Installed and in use"
            except Exception as exc:  # noqa: BLE001 - the model is installed either way
                logger.warning("Model %s installed but could not be switched to: %s", job.model, exc)
                status = f"Installed. Choose it in Settings to use it ({exc})"
        with _lock:
            job.state, job.status, job.in_use = "success", status, status == "Installed and in use"
    finally:
        with _lock:
            job.finished_at = time.time()
        provider.close()
