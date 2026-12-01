"""Selectable model tiers for the Settings page.

Three named tiers rather than a free-text box: a recruiter should be able to
trade accuracy against speed without knowing what a quantisation is. Each tier
resolves to whichever concrete model is actually installed, so switching never
points the application at something that is not there.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from backend.core.config import get_settings
from backend.core.logging_config import get_logger

logger = get_logger(__name__)


@dataclass
class ModelTier:
    key: str
    label: str
    summary: str
    # Preferred concrete model ids, best first. The first one installed wins.
    candidates: List[str]
    approx_weights_gb: float
    quality: int                 # 1-5, extraction reliability
    speed: str                   # fast | moderate | slow
    good_for: str
    pull_hint: str = ""
    notes: str = ""
    extras: Dict[str, Any] = field(default_factory=dict)


# Two models, both top tier, strongest first. The smaller and general-purpose
# builds that used to fill a "balanced" and a "fastest" tier are gone: they
# invented experience figures, skipped roles and mis-sorted skills often enough
# that the time they saved was not worth the reading.
MODEL_TIERS: List[ModelTier] = [
    ModelTier(
        key="accurate",
        label="Most accurate",
        summary="The best CV reading this application can do. Needs about 24 GB of RAM and 21 GB of free disk.",
        candidates=["qwen3:30b-a3b-instruct-2507-q4_K_M", "qwen3:30b-a3b"],
        approx_weights_gb=18.6,
        quality=5,
        speed="slow",
        good_for="Every shortlist that matters: senior roles, unusual layouts, scanned CVs.",
        notes=(
            "A mixture-of-experts model: only about 3B parameters run per token, so it is "
            "quicker than its size suggests once it is loaded."
        ),
    ),
    ModelTier(
        key="lighter",
        label="Accurate, lighter",
        summary="Almost as careful, half the download. For a PC with about 16 GB of RAM.",
        candidates=["qwen3:14b"],
        approx_weights_gb=9.3,
        quality=4,
        speed="moderate",
        good_for="Day-to-day screening on a normal office laptop.",
        notes=(
            "Dense 14B: every parameter runs for every token, so it is slower per token than "
            "the 30B model but needs far less memory."
        ),
    ),
]

TIER_BY_KEY = {tier.key: tier for tier in MODEL_TIERS}

# Approximate download and memory size of each candidate, for picking one that fits.
MODEL_SIZES_GB: Dict[str, float] = {
    "qwen3:30b-a3b-instruct-2507-q4_K_M": 18.6, "qwen3:30b-a3b": 18.6, "qwen3:14b": 9.3,
}


def download_target(tier: ModelTier, usable_gb: float) -> str:
    """The model to download for a tier: its best candidate that fits this machine."""
    if usable_gb > 0:
        for candidate in tier.candidates:
            if MODEL_SIZES_GB.get(candidate, tier.approx_weights_gb) <= usable_gb:
                return candidate
    return tier.candidates[0]


def _installed_models() -> List[str]:
    """Model ids the configured server currently has, or an empty list."""
    from backend.services.llm.factory import get_provider

    try:
        status = get_provider().health_check()
    except Exception as exc:  # noqa: BLE001 - the picker must render regardless
        logger.info("Could not list installed models: %s", exc)
        return []
    return list(status.models_available or [])


def _matches(candidate: str, installed: str) -> bool:
    """True when an installed id satisfies a catalogue entry.

    Ollama reports "qwen3:8b"; a catalogue entry may name "qwen3:8b" or the
    bare family. Tag-less names match any tag of the same family.
    """
    candidate, installed = candidate.lower(), installed.lower()
    if candidate == installed:
        return True
    if ":" not in candidate and installed.startswith(f"{candidate}:"):
        return True
    if ":" not in installed and candidate.startswith(f"{installed}:"):
        return True
    return False


def resolve_tier(tier: ModelTier, installed: List[str]) -> Optional[str]:
    """The best installed model for a tier, or ``None`` if none is present."""
    for wanted in tier.candidates:
        for present in installed:
            if _matches(wanted, present):
                return present
    return None


def _candidate_rank(tier: ModelTier, model: str) -> int:
    """Position of an installed model in the tier's preference order."""
    for index, wanted in enumerate(tier.candidates):
        if _matches(wanted, model):
            return index
    return len(tier.candidates)


def tier_for_model(model: str, installed: Optional[List[str]] = None) -> Optional[str]:
    """Which tier the currently configured model belongs to."""
    if not model:
        return None
    for tier in MODEL_TIERS:
        for wanted in tier.candidates:
            if _matches(wanted, model):
                return tier.key
    return None


def catalogue() -> Dict[str, Any]:
    """The three tiers, annotated with what this machine can actually run."""
    from backend.core.hardware import detect_hardware

    settings = get_settings()
    installed = _installed_models()

    profile = None
    try:
        profile = detect_hardware()
        usable_gb = max(profile.best_vram_gb - 1.6, profile.ram_total_gb - 5.0, 0.0)
    except Exception:  # noqa: BLE001 - never block the picker on hardware probing
        usable_gb = 0.0

    entries: List[Dict[str, Any]] = []
    for tier in MODEL_TIERS:
        resolved = resolve_tier(tier, installed)
        target = download_target(tier, usable_gb)
        size_gb = MODEL_SIZES_GB.get(resolved or target, tier.approx_weights_gb)
        fits = usable_gb <= 0 or size_gb <= usable_gb
        # A weaker candidate is installed but the tier's own pick is not: offer it.
        upgrade = (
            target
            if resolved and not _matches(target, resolved)
            and tier.candidates.index(target) < _candidate_rank(tier, resolved)
            else None
        )
        entries.append(
            {
                "key": tier.key,
                "label": tier.label,
                "summary": tier.summary,
                "quality": tier.quality,
                "speed": tier.speed,
                "good_for": tier.good_for,
                "notes": tier.notes,
                "approx_weights_gb": size_gb,
                "installed_model": resolved,
                "is_installed": resolved is not None,
                "fits_memory": fits,
                "pull_model": target,
                "pull_size_gb": MODEL_SIZES_GB.get(target, tier.approx_weights_gb),
                "upgrade_model": upgrade,
                "pull_hint": f"ollama pull {target}",
                "preferred": tier.candidates[0],
                "warning": (
                    None
                    if fits
                    else (
                        f"Needs about {size_gb:g} GB of memory for its weights; "
                        f"roughly {usable_gb:.1f} GB is usable on this machine."
                    )
                ),
            }
        )

    from backend.core.hardware import RETIRED_MODELS

    rows = offered_models(installed, settings.llm.model, profile)
    current = (settings.llm.model or "").strip().lower()
    return {
        "tiers": entries,
        "models": rows,
        "current_model": settings.llm.model,
        "current_is_retired": current in RETIRED_MODELS,
        "current_is_offered": any(row["in_use"] for row in rows),
        "current_tier": tier_for_model(settings.llm.model, installed),
        "installed_models": installed,
        "usable_memory_gb": round(usable_gb, 1),
        "note": (
            "Switching only changes which model future extractions use. Candidates already "
            "in the database keep the data they were extracted with; reprocess a CV to redo it "
            "with the new model."
        ),
    }


def offered_models(installed: List[str], current_model: str, profile: Any = None) -> List[Dict[str, Any]]:
    """The models on offer, with what this PC makes of each.

    Two only, both top tier, most accurate first, and the one the hardware check
    recommends is marked. A model larger than this PC's memory can still be
    downloaded, with the warning attached; only a full disk stops a download.
    """
    from backend.core.hardware import MODEL_CATALOGUE, recommend_models

    report: Dict[str, Any] = {}
    if profile is not None:
        try:
            report = recommend_models(profile)
        except Exception:  # noqa: BLE001 - the list still renders without verdicts
            report = {}
    verdicts = {m["id"]: m for m in report.get("all_models", [])}
    recommended = (report.get("recommended") or {}).get("id")

    rows: List[Dict[str, Any]] = []
    for entry in MODEL_CATALOGUE:
        model_id = entry["id"]
        present = next((m for m in installed if _matches(model_id, m)), None)
        verdict = verdicts.get(model_id, {})
        rows.append(
            {
                "id": model_id,
                "family": entry["family"],
                "size_gb": entry["weights_gb"],
                "quality": entry["quality"],
                "notes": entry["notes"],
                "installed": present is not None,
                "in_use": _matches(model_id, current_model or ""),
                "fits_memory": bool(verdict.get("fits_memory", True)),
                # Only the free disk decides whether it can be downloaded at all.
                "can_download": bool(verdict.get("fits_disk", True)),
                "memory_note": verdict.get("memory_reason"),
                "disk_note": verdict.get("disk_reason"),
                "speed": verdict.get("expected_speed"),
                "recommended": model_id == recommended,
            }
        )
    return rows


def select_tier(key: str) -> Dict[str, Any]:
    """Point the application at the model behind a tier.

    Raises ``ValueError`` when the tier has no installed model, with the exact
    command to install one.
    """
    from backend.core.config import update_settings
    from backend.services.llm.factory import reset_provider

    tier = TIER_BY_KEY.get(key)
    if tier is None:
        raise ValueError(f"Unknown model tier '{key}'. Choose one of: {', '.join(TIER_BY_KEY)}.")

    installed = _installed_models()
    resolved = resolve_tier(tier, installed)
    if resolved is None:
        raise ValueError(
            f"No model for the '{tier.label}' tier is installed. "
            f"Download one from the Qwen3 models list, or run: ollama pull {tier.candidates[0]}"
        )

    update_settings({"llm": {"model": resolved}})
    reset_provider()
    logger.info("Model tier switched to '%s' using %s", tier.label, resolved)

    return {
        "tier": tier.key,
        "label": tier.label,
        "model": resolved,
        "message": f"Now using {resolved} for the '{tier.label}' tier.",
    }
