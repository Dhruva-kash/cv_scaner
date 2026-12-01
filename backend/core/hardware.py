"""Hardware detection and honest local-model sizing (requirements 3 and 50).

The recommendation rule is deliberately conservative: a model is only offered if
its quantised weights fit the detected memory with headroom for the KV cache and
the operating system. If Qwen3-30B-A3B does not fit, we say so.
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import psutil

from backend.core.logging_config import get_logger

logger = get_logger(__name__)

# Approximate on-disk / in-memory weight sizes in GB.
# Qwen3-30B-A3B is a mixture-of-experts model: 30B total parameters but only
# ~3B active per token. All weights must still be resident, so sizing follows
# total parameters while speed follows the active count.
# Models this application used to ship with or fall back to. None is offered any
# more: the small ones invented experience figures and skipped roles, and the
# general-purpose 8B models read a CV less carefully than Qwen3-14B. The
# launcher replaces one on its next start, and the Settings page says so while
# one is in use.
RETIRED_MODELS = frozenset(
    {
        "qwen2.5:3b", "qwen2.5:7b", "qwen3:4b", "qwen3:4b-instruct-2507-q4_K_M", "qwen3:8b",
        "llama3:latest", "llama3:8b", "llama3.1:latest", "llama3.1:8b", "mistral:7b",
    }
)

# Ids are exact Ollama tags (checked against the registry), so "ollama pull <id>"
# always works and the id matches what Ollama reports once installed. Only the
# two most accurate builds are offered: on a screening decision a weaker model
# costs more than the time it saves.
MODEL_CATALOGUE: List[Dict[str, Any]] = [
    {
        "id": "qwen3:30b-a3b-instruct-2507-q4_K_M",
        "family": "Qwen3-30B-A3B",
        "quantization": "4-bit (Q4_K_M)",
        "weights_gb": 18.6,
        "active_params_b": 3.0,
        "quality": 5,
        "notes": "Mixture-of-experts. Best extraction quality; only ~3B parameters active per token, so it is fast once resident.",
    },
    {
        "id": "qwen3:14b",
        "family": "Qwen3-14B",
        "quantization": "4-bit (Q4_K_M)",
        "weights_gb": 9.3,
        "active_params_b": 14.0,
        "quality": 4,
        "notes": "Dense 14B. Reliable structured output; every parameter is active, so slower per token than the MoE model.",
    },
]

# Room to leave on the drive after a download, matching the launcher's own
# check. Enough that the database, the exports and Windows itself still have
# somewhere to write, without blocking a download over a rounding difference.
DOWNLOAD_HEADROOM_GB = 1.0

# Memory not available to model weights: OS, this application, and the KV cache
# for a 12k context. Deliberately generous so recommendations do not overpromise.
GPU_OVERHEAD_GB = 2.2
CPU_OVERHEAD_GB = 5.0

# Past this many active parameters a dense model is slow on a CPU (roughly half
# an hour per CV on a typical laptop). It is still recommended when it fits:
# accuracy comes first, and the recruiter is told what to expect.
CPU_ACTIVE_PARAMS_LIMIT_B = 8.0


@dataclass
class GPUInfo:
    name: str
    vram_gb: float
    vendor: str
    source: str


@dataclass
class HardwareProfile:
    os_name: str
    os_version: str
    cpu_name: str
    cpu_physical_cores: Optional[int]
    cpu_logical_cores: Optional[int]
    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    gpus: List[GPUInfo] = field(default_factory=list)

    @property
    def best_vram_gb(self) -> float:
        return max((g.vram_gb for g in self.gpus), default=0.0)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "os_name": self.os_name,
            "os_version": self.os_version,
            "cpu_name": self.cpu_name,
            "cpu_physical_cores": self.cpu_physical_cores,
            "cpu_logical_cores": self.cpu_logical_cores,
            "ram_total_gb": round(self.ram_total_gb, 1),
            "ram_available_gb": round(self.ram_available_gb, 1),
            "disk_free_gb": round(self.disk_free_gb, 1),
            "gpus": [
                {"name": g.name, "vram_gb": round(g.vram_gb, 1), "vendor": g.vendor, "source": g.source}
                for g in self.gpus
            ],
            "best_vram_gb": round(self.best_vram_gb, 1),
        }


def _detect_cpu_name() -> str:
    system = platform.system()
    try:
        if system == "Windows":
            out = subprocess.run(
                ["wmic", "cpu", "get", "name"], capture_output=True, text=True, timeout=8
            )
            lines = [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]
            if len(lines) > 1:
                return lines[1]
        elif system == "Linux":
            with open("/proc/cpuinfo", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.lower().startswith("model name"):
                        return line.split(":", 1)[1].strip()
        elif system == "Darwin":
            out = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=8
            )
            if out.stdout.strip():
                return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.processor() or platform.machine() or "Unknown CPU"


def _detect_nvidia() -> List[GPUInfo]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return []

    gpus: List[GPUInfo] = []
    for line in out.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            try:
                gpus.append(
                    GPUInfo(name=parts[0], vram_gb=float(parts[1]) / 1024.0, vendor="NVIDIA", source="nvidia-smi")
                )
            except ValueError:
                continue
    return gpus


def _detect_windows_gpus() -> List[GPUInfo]:
    """Fall back to WMI for AMD/Intel/older adapters.

    AdapterRAM is a 32-bit field and under-reports past 4 GB, so the value is
    treated as a floor and flagged as approximate.
    """
    if platform.system() != "Windows":
        return []
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_VideoController | ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)\" }",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return []

    gpus: List[GPUInfo] = []
    for line in out.stdout.splitlines():
        if "|" not in line:
            continue
        name, _, ram = line.partition("|")
        name = name.strip()
        if not name:
            continue
        try:
            vram_gb = max(0.0, int(ram.strip() or 0) / (1024 ** 3))
        except ValueError:
            vram_gb = 0.0
        vendor = "NVIDIA" if "nvidia" in name.lower() else "AMD" if "amd" in name.lower() or "radeon" in name.lower() else "Intel" if "intel" in name.lower() else "Unknown"
        gpus.append(GPUInfo(name=name, vram_gb=vram_gb, vendor=vendor, source="wmi (approximate)"))
    return gpus


def _is_integrated(gpu: GPUInfo) -> bool:
    lowered = gpu.name.lower()
    return any(tag in lowered for tag in ("uhd graphics", "hd graphics", "iris", "vega 3", "vega 7", "radeon graphics"))


def detect_hardware() -> HardwareProfile:
    """Read the machine's CPU, memory, disk, and GPU inventory."""
    vm = psutil.virtual_memory()
    try:
        _, _, free = shutil.disk_usage(platform.system() == "Windows" and "C:/" or "/")
        disk_free_gb = free / (1024 ** 3)
    except OSError:
        disk_free_gb = 0.0

    gpus = _detect_nvidia()
    if not gpus:
        gpus = _detect_windows_gpus()

    return HardwareProfile(
        os_name=platform.system(),
        os_version=platform.platform(),
        cpu_name=_detect_cpu_name(),
        cpu_physical_cores=psutil.cpu_count(logical=False),
        cpu_logical_cores=psutil.cpu_count(logical=True),
        ram_total_gb=vm.total / (1024 ** 3),
        ram_available_gb=vm.available / (1024 ** 3),
        disk_free_gb=disk_free_gb,
        gpus=gpus,
    )


def recommend_models(profile: HardwareProfile) -> Dict[str, Any]:
    """Rank the catalogue against detected memory and explain each verdict."""
    usable_gpus = [g for g in profile.gpus if g.vram_gb >= 3.0 and not _is_integrated(g)]
    vram = max((g.vram_gb for g in usable_gpus), default=0.0)
    gpu_budget = max(0.0, vram - GPU_OVERHEAD_GB)
    cpu_budget = max(0.0, profile.ram_total_gb - CPU_OVERHEAD_GB)

    evaluated: List[Dict[str, Any]] = []
    for model in MODEL_CATALOGUE:
        weights = float(model["weights_gb"])
        fits_gpu = weights <= gpu_budget
        fits_cpu = weights <= cpu_budget
        fits_disk = weights + DOWNLOAD_HEADROOM_GB <= profile.disk_free_gb

        if fits_gpu:
            placement, speed = "gpu", "fast"
        elif fits_cpu and gpu_budget > 0 and weights <= gpu_budget + cpu_budget:
            placement, speed = "hybrid", "moderate"
        elif fits_cpu:
            placement, speed = "cpu", "slow" if model["active_params_b"] > 8 else "moderate"
        else:
            placement, speed = "none", "n/a"

        # Kept apart: too big for the memory is a warning, too big for the free
        # disk is the only thing that makes a download impossible.
        memory_reason = (
            f"Needs about {weights:.1f} GB of weights; only {cpu_budget:.1f} GB of system RAM is usable "
            "after OS overhead."
            if placement == "none"
            else None
        )
        disk_reason = (
            f"Not enough free disk to download it: needs about "
            f"{weights + DOWNLOAD_HEADROOM_GB:.1f} GB, "
            f"{profile.disk_free_gb:.1f} GB free."
            if not fits_disk
            else None
        )
        reasons: List[str] = [r for r in (memory_reason, disk_reason) if r]
        if placement == "cpu" and model["active_params_b"] > CPU_ACTIVE_PARAMS_LIMIT_B:
            reasons.append(
                "CPU-only inference on a dense model this size is slow; expect roughly 15 to 50 minutes per CV."
            )
        if placement == "cpu" and model["active_params_b"] <= 3.5 and weights > 10:
            reasons.append("Mixture-of-experts keeps CPU inference tolerable because only a few billion parameters run per token.")

        evaluated.append(
            {
                **model,
                "fits_gpu": fits_gpu,
                "fits_cpu": fits_cpu,
                "fits_disk": fits_disk,
                "fits_memory": placement != "none",
                "memory_reason": memory_reason,
                "disk_reason": disk_reason,
                "runnable": placement != "none" and fits_disk,
                "placement": placement,
                "expected_speed": speed,
                "reasons": reasons,
            }
        )

    def rank_key(m: Dict[str, Any]) -> tuple:
        # Accuracy first: the best model that fits wins even when it is slower.
        # Placement only breaks ties between models of equal quality.
        placement_rank = {"gpu": 0, "hybrid": 1, "cpu": 2, "none": 3}[m["placement"]]
        return (0 if m["runnable"] else 1, -m["quality"], placement_rank)

    ordered = sorted(evaluated, key=rank_key)
    runnable = [m for m in ordered if m["runnable"]]

    primary = runnable[0] if runnable else None
    alternative = next((m for m in runnable[1:] if m["family"] != (primary or {}).get("family")), None)

    if primary is None:
        reason = (
            f"No catalogued Qwen3 build fits this machine. Detected {profile.ram_total_gb:.1f} GB RAM, "
            f"{vram:.1f} GB usable VRAM and {profile.disk_free_gb:.1f} GB free disk."
        )
    elif gpu_budget <= 0:
        reason = (
            f"No dedicated GPU with usable VRAM was detected, so inference runs on the CPU against "
            f"{profile.ram_total_gb:.1f} GB of RAM. {primary['family']} is the most accurate build that fits. "
            "Accuracy is put ahead of speed, so expect a CPU to take many minutes per CV."
        )
    else:
        reason = (
            f"{vram:.1f} GB of VRAM is available ({gpu_budget:.1f} GB after runtime overhead). "
            f"{primary['family']} at {primary['quantization']} is the most accurate build that fits "
            f"({'fully on the GPU' if primary['placement'] == 'gpu' else 'split between the GPU and system RAM'})."
        )

    blocked_30b = [m for m in evaluated if m["family"] == "Qwen3-30B-A3B" and not m["runnable"]]
    warnings: List[str] = []
    if blocked_30b and (primary is None or primary["family"] != "Qwen3-30B-A3B"):
        warnings.append(
            "Qwen3-30B-A3B was requested as the preferred model but does not fit this machine. "
            + blocked_30b[0]["reasons"][0]
        )
    if profile.disk_free_gb < 12:
        warnings.append(
            f"Only {profile.disk_free_gb:.1f} GB of disk is free. Model downloads and the exports folder both need room."
        )
    if not usable_gpus and profile.gpus:
        warnings.append(
            "Only an integrated GPU was detected. Integrated graphics share system RAM and are not used for inference here."
        )

    return {
        "hardware": profile.to_dict(),
        "budgets": {
            "gpu_weight_budget_gb": round(gpu_budget, 1),
            "cpu_weight_budget_gb": round(cpu_budget, 1),
            "gpu_overhead_gb": GPU_OVERHEAD_GB,
            "cpu_overhead_gb": CPU_OVERHEAD_GB,
        },
        "recommended": primary,
        "alternative": alternative,
        "reason": reason,
        "recommended_runtime": "Ollama" if platform.system() in {"Windows", "Darwin"} else "Ollama or vLLM",
        "warnings": warnings,
        "all_models": ordered,
        "disclaimer": (
            "Sizing is based on quantised weight size versus detected memory. "
            "Throughput depends on your runtime, context length and storage speed, and has not been benchmarked on this machine."
        ),
    }


def hardware_report() -> Dict[str, Any]:
    return recommend_models(detect_hardware())


def default_model(profile: HardwareProfile) -> str:
    """The model a new install should use: the one the hardware card recommends."""
    recommended = recommend_models(profile)["recommended"]
    # Neither offered model fits: the lighter of the two is still the best
    # chance, and the Settings page says what this PC is short of.
    return recommended["id"] if recommended else MODEL_CATALOGUE[-1]["id"]
