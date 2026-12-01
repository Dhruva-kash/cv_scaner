"""Model choice, model downloads, and the model-call safeguards.

No network and no model: HTTP is served by httpx's mock transport.
"""
from __future__ import annotations

import json
import time

import httpx
import pytest

import launcher
from backend.core.config import get_settings
from backend.core.hardware import MODEL_CATALOGUE, RETIRED_MODELS, GPUInfo, HardwareProfile, default_model
from backend.services.llm import pulls
from backend.services.llm.base import ChatMessage, LLMError, LLMResponse
from backend.services.llm.catalogue import MODEL_TIERS, download_target
from backend.services.llm.factory import structured_call
from backend.services.llm.ollama import OllamaProvider
from backend.services.llm.openai_compat import _without_thinking
from backend.schemas.cv import CV_JSON_SCHEMA, CVExtraction
from tests.conftest import minimal_extraction


def _machine(ram_gb: float, vram_gb: float = 0.0, disk_gb: float = 200.0) -> HardwareProfile:
    gpus = [GPUInfo("NVIDIA GeForce RTX", vram_gb, "NVIDIA", "nvidia-smi")] if vram_gb else []
    return HardwareProfile("Windows", "11", "CPU", 8, 16, ram_gb, ram_gb / 2, disk_gb, gpus)


class TestModelChoice:
    @pytest.mark.parametrize(
        "machine,expected",
        [
            # Accuracy first: a CPU gets the best model that fits, however slow.
            (_machine(16), "qwen3:14b"),
            (_machine(24), "qwen3:30b-a3b-instruct-2507-q4_K_M"),
            (_machine(16, vram_gb=12), "qwen3:14b"),
            (_machine(16, vram_gb=6), "qwen3:14b"),
            (_machine(32, vram_gb=8), "qwen3:30b-a3b-instruct-2507-q4_K_M"),
            (_machine(32, vram_gb=24), "qwen3:30b-a3b-instruct-2507-q4_K_M"),
            # Neither offered model fits: the lighter of the two is still the
            # best chance, and Settings says what the machine is short of.
            (_machine(12), "qwen3:14b"),
            (_machine(8), "qwen3:14b"),
            (_machine(16, disk_gb=6), "qwen3:14b"),
        ],
    )
    def test_default_is_sized_to_the_machine(self, machine, expected):
        assert default_model(machine) == expected

    def test_a_slow_but_better_model_is_recommended_with_a_warning(self):
        from backend.core.hardware import recommend_models

        report = recommend_models(_machine(16))
        assert report["recommended"]["id"] == "qwen3:14b"
        assert report["recommended"]["expected_speed"] == "slow"
        assert any("minutes per CV" in r for r in report["recommended"]["reasons"])
        # Nothing lighter is offered any more, and the 30B does not fit 16 GB,
        # so there is no alternative to show.
        assert report["alternative"] is None

    def test_only_the_two_top_models_are_offered(self):
        assert [m["id"] for m in MODEL_CATALOGUE] == [
            "qwen3:30b-a3b-instruct-2507-q4_K_M", "qwen3:14b",
        ]
        assert [t.key for t in MODEL_TIERS] == ["accurate", "lighter"]

    def test_a_weaker_model_is_offered_nowhere(self):
        offered = {m["id"] for m in MODEL_CATALOGUE} | {c for t in MODEL_TIERS for c in t.candidates}
        assert not offered & RETIRED_MODELS

    def test_a_tier_downloads_its_best_model_that_fits(self):
        accurate = next(t for t in MODEL_TIERS if t.key == "accurate")
        lighter = next(t for t in MODEL_TIERS if t.key == "lighter")
        assert download_target(accurate, usable_gb=30) == accurate.candidates[0]
        # Too small for the 30B tier: a download still gets that tier's own
        # model, and the lighter tier is the one that fits.
        assert download_target(accurate, usable_gb=10.8) == accurate.candidates[0]
        assert download_target(lighter, usable_gb=10.8) == "qwen3:14b"


class TestLauncherUpgrade:
    @pytest.fixture
    def install(self, monkeypatch, tmp_path):
        """A launcher install whose settings say ``model``, with Ollama faked out."""
        monkeypatch.setattr(launcher, "_project_root", lambda: str(tmp_path))
        monkeypatch.delenv("LLM_MODEL", raising=False)
        monkeypatch.setattr(launcher, "recommended_model", lambda: "qwen3:14b")
        monkeypatch.setattr(launcher, "_ollama_exe", lambda: "ollama")
        monkeypatch.setattr(launcher, "_ollama_reachable", lambda: True)
        monkeypatch.setattr(launcher, "_has_room_for", lambda model: True)
        # The launcher asks before downloading gigabytes. These tests are about
        # which model it settles on, so they press Enter, which accepts; that
        # the question is asked at all is held in test_launcher_model_bootstrap.
        monkeypatch.setattr("builtins.input", lambda prompt="": "")
        installed = []
        monkeypatch.setattr(launcher, "_get_installed_models", lambda: list(installed))

        def setup(model, *, have, download_works):
            if model:
                launcher.persist_runtime_model(model)
            installed[:] = have
            pulled = []

            def pull(name):
                pulled.append(name)
                if download_works:
                    installed.append(name)

            monkeypatch.setattr(launcher, "_pull_model", pull)
            return pulled

        return setup

    def test_a_model_chosen_by_hand_is_kept(self, monkeypatch):
        # Not offered, not retired: somebody pointed the application at it on
        # purpose, so the launcher leaves it alone.
        monkeypatch.setattr(launcher, "_configured_model", lambda: "gemma3:27b")
        monkeypatch.setattr(launcher, "recommended_model", lambda: "qwen3:14b")
        assert launcher.choose_model() == ("gemma3:27b", None)

    def test_a_retired_model_is_upgraded(self, monkeypatch):
        monkeypatch.setattr(launcher, "_configured_model", lambda: "llama3.1:8b")
        monkeypatch.setattr(launcher, "recommended_model", lambda: "qwen3:14b")
        assert launcher.choose_model() == ("qwen3:14b", "llama3.1:8b")

    def test_the_retired_default_is_replaced(self, install):
        pulled = install("qwen2.5:3b", have=["qwen2.5:3b"], download_works=True)
        launcher.setup_ollama()
        assert pulled == ["qwen3:14b"]
        assert launcher._read_runtime_model() == "qwen3:14b"

    def test_a_failed_upgrade_keeps_the_old_model_working(self, install):
        pulled = install("qwen2.5:3b", have=["qwen2.5:3b"], download_works=False)
        launcher.setup_ollama()
        assert pulled == ["qwen3:14b"]
        assert launcher._read_runtime_model() == "qwen2.5:3b"

    def test_a_fresh_install_gets_the_sized_model(self, install):
        pulled = install(None, have=[], download_works=True)
        launcher.setup_ollama()
        assert pulled == ["qwen3:14b"]
        assert launcher._read_runtime_model() == "qwen3:14b"

    def test_without_room_for_the_best_model_the_next_best_is_used(self, install, monkeypatch):
        monkeypatch.setattr(
            launcher, "recommended_model", lambda: "qwen3:30b-a3b-instruct-2507-q4_K_M"
        )
        monkeypatch.setattr(launcher, "_has_room_for", lambda model: "30b" not in model)
        pulled = install(None, have=[], download_works=True)
        launcher.setup_ollama()
        assert pulled == ["qwen3:14b"]
        assert launcher._read_runtime_model() == "qwen3:14b"

    def test_without_room_an_installed_smaller_model_needs_no_download(self, install, monkeypatch):
        monkeypatch.setattr(
            launcher, "recommended_model", lambda: "qwen3:30b-a3b-instruct-2507-q4_K_M"
        )
        monkeypatch.setattr(launcher, "_has_room_for", lambda model: False)
        pulled = install(None, have=["qwen3:14b"], download_works=True)
        launcher.setup_ollama()
        assert pulled == []
        assert launcher._read_runtime_model() == "qwen3:14b"

    def test_without_room_for_any_upgrade_the_old_model_keeps_working(self, install, monkeypatch):
        monkeypatch.setattr(launcher, "recommended_model", lambda: "qwen3:14b")
        monkeypatch.setattr(launcher, "_has_room_for", lambda model: False)
        pulled = install("qwen2.5:3b", have=["qwen2.5:3b"], download_works=True)
        launcher.setup_ollama()
        assert pulled == []
        assert launcher._read_runtime_model() == "qwen2.5:3b"


def _ollama(handler) -> OllamaProvider:
    provider = OllamaProvider(get_settings().llm)
    provider._client = httpx.Client(transport=httpx.MockTransport(handler))
    return provider


def _ndjson(*events) -> bytes:
    return b"".join(json.dumps(e).encode() + b"\n" for e in events)


class TestNoModelInstalled:
    """Deleting the last model made every page fail with a 500."""

    def _server(self, models_payload, tags_payload=None):
        def handler(request):
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json=models_payload)
            if request.url.path.endswith("/api/tags"):
                return httpx.Response(200, json=tags_payload if tags_payload is not None else {"models": None})
            return httpx.Response(404)

        return _ollama(handler)

    def test_a_server_with_no_models_reports_that_instead_of_raising(self):
        # Ollama answers {"data": null} once the last model is removed, and
        # "null is not iterable" took the whole status endpoint down with it.
        status = self._server({"object": "list", "data": None}).health_check()
        assert status.available is True
        assert status.model_present is False
        assert status.models_available == []
        assert "no models" in status.detail
        assert "Settings page" in status.detail

    def test_the_installed_model_list_survives_a_null_answer(self):
        assert self._server({"data": None}).list_local_models() == []

    def test_the_status_endpoint_stays_up_with_no_models(self, monkeypatch):
        from fastapi.testclient import TestClient

        from backend.main import app
        from backend.services.llm import factory

        provider = self._server({"object": "list", "data": None})
        monkeypatch.setattr(factory, "get_provider", lambda: provider)
        response = TestClient(app).get("/api/system/llm")
        assert response.status_code == 200
        assert response.json()["model_present"] is False


class TestModelDownload:
    def test_progress_streams_until_success(self):
        seen = []

        def handler(request):
            assert json.loads(request.content)["stream"] is True
            return httpx.Response(200, content=_ndjson(
                {"status": "pulling manifest"},
                {"status": "pulling abc", "digest": "sha256:abc", "total": 100, "completed": 40},
                {"status": "pulling abc", "digest": "sha256:abc", "total": 100, "completed": 100},
                {"status": "success"},
            ))

        _ollama(handler).pull_model("qwen3:8b", on_progress=seen.append)
        assert [e["status"] for e in seen][-1] == "success"

    def test_ollamas_own_error_reaches_the_user(self):
        def handler(request):
            return httpx.Response(200, content=_ndjson(
                {"status": "pulling manifest"}, {"error": "pull model manifest: file does not exist"}
            ))

        with pytest.raises(LLMError, match="file does not exist"):
            _ollama(handler).pull_model("qwen3:typo")

    def test_a_stream_that_stops_early_is_a_failure(self):
        def handler(request):
            return httpx.Response(200, content=_ndjson({"status": "pulling abc", "digest": "d", "total": 9}))

        with pytest.raises(LLMError, match="resumes"):
            _ollama(handler).pull_model("qwen3:8b")

    @pytest.mark.parametrize("pasted", ["qwen3:8b", "  qwen3:8b ", "ollama pull qwen3:8b"])
    def test_a_pasted_command_is_accepted(self, pasted):
        # The Settings button used to send "ollama pull <name>" as the model name.
        assert pulls.validate_model_name(pasted) == "qwen3:8b"

    @pytest.mark.parametrize("bad", ["", "qwen3 8b", "qwen3:8b; rm -rf", "../../etc"])
    def test_a_bad_name_is_refused(self, bad):
        with pytest.raises(ValueError):
            pulls.validate_model_name(bad)

    def test_a_background_download_reports_progress_to_completion(self, monkeypatch):
        def fake_pull(self, model, on_progress=None):
            for done in (30, 100):
                on_progress({"status": "pulling abc", "digest": "abc", "total": 100, "completed": done})
            on_progress({"status": "success"})

        monkeypatch.setattr(OllamaProvider, "server_version", lambda self: "0.34.1")
        monkeypatch.setattr(OllamaProvider, "pull_model", fake_pull)

        job = pulls.start_pull("test-model:1b")
        for _ in range(100):
            if job.state != "running":
                break
            time.sleep(0.02)
        state = next(p for p in pulls.list_pulls() if p["model"] == "test-model:1b")
        assert state["state"] == "success"
        assert state["percent"] == 100.0

    def test_without_ollama_the_download_is_refused_at_once(self, monkeypatch):
        monkeypatch.setattr(OllamaProvider, "server_version", lambda self: None)
        with pytest.raises(ValueError, match="needs Ollama"):
            pulls.start_pull("qwen3:8b")


class TestDownloadAndUse:
    """Qwen3 from the Settings page: download and switch in one step, or switch to one installed."""

    @pytest.fixture(autouse=True)
    def own_settings(self, tmp_path, monkeypatch):
        from backend.core import config

        monkeypatch.setattr(config, "RUNTIME_SETTINGS_FILE", tmp_path / "settings.json")
        config.reset_settings_cache()
        monkeypatch.setattr(OllamaProvider, "server_version", lambda self: "0.34.1")
        monkeypatch.setattr("backend.core.hardware.detect_hardware", lambda: _machine(16, disk_gb=200))
        yield
        config.reset_settings_cache()

    @staticmethod
    def finish(job):
        for _ in range(200):
            if job.state != "running":
                return job
            time.sleep(0.02)
        raise AssertionError("the download never finished")

    def test_download_and_use_switches_once_installed(self, monkeypatch):
        monkeypatch.setattr(OllamaProvider, "pull_model", lambda self, m, on_progress=None: on_progress({"status": "success"}))
        job = self.finish(pulls.start_pull("qwen3:4b-instruct-2507-q4_K_M", use_when_done=True))
        assert (job.state, job.in_use, job.status) == ("success", True, "Installed and in use")
        assert get_settings().llm.model == "qwen3:4b-instruct-2507-q4_K_M"

    def test_a_plain_download_leaves_the_model_in_use_alone(self, monkeypatch):
        before = get_settings().llm.model
        monkeypatch.setattr(OllamaProvider, "pull_model", lambda self, m, on_progress=None: on_progress({"status": "success"}))
        job = self.finish(pulls.start_pull("plain-download:1b"))
        assert job.state == "success" and not job.in_use
        assert get_settings().llm.model == before

    def test_a_failed_download_never_switches(self, monkeypatch):
        before = get_settings().llm.model

        def fail(self, model, on_progress=None):
            raise LLMError("disk full")

        monkeypatch.setattr(OllamaProvider, "pull_model", fail)
        job = self.finish(pulls.start_pull("failing-download:1b", use_when_done=True))
        assert job.state == "error" and "disk full" in job.error
        assert get_settings().llm.model == before

    def test_use_switches_only_to_an_installed_model(self, monkeypatch):
        from fastapi.testclient import TestClient

        from backend.main import app
        from backend.services.llm import catalogue

        monkeypatch.setattr(catalogue, "_installed_models", lambda: ["qwen3:14b"])
        client = TestClient(app)
        assert client.post(
            "/api/system/models/use", json={"model": "qwen3:30b-a3b-instruct-2507-q4_K_M"}
        ).status_code == 400
        response = client.post("/api/system/models/use", json={"model": "qwen3:14b"})
        assert response.status_code == 200
        assert get_settings().llm.model == "qwen3:14b"
        in_use = [m["id"] for m in response.json()["catalogue"]["models"] if m["in_use"]]
        assert in_use == ["qwen3:14b"]

    def test_both_offered_models_are_listed_with_their_verdict(self):
        from backend.services.llm.catalogue import offered_models

        rows = {
            m["id"]: m
            for m in offered_models(["qwen3:14b"], "qwen3:14b", _machine(16, disk_gb=8))
        }
        assert set(rows) == {m["id"] for m in MODEL_CATALOGUE}
        assert rows["qwen3:14b"]["installed"] and rows["qwen3:14b"]["in_use"]
        assert rows["qwen3:14b"]["fits_memory"]
        # 16 GB of RAM cannot hold the 30B, and 8 GB of free disk could not
        # take the download either.
        big = rows["qwen3:30b-a3b-instruct-2507-q4_K_M"]
        assert not big["fits_memory"] and not big["can_download"]
        assert "disk" in big["disk_note"]

    def test_a_model_larger_than_the_memory_can_still_be_downloaded(self):
        from backend.services.llm.catalogue import offered_models

        # 8 GB of RAM cannot hold the 30B, but a roomy disk can still take it:
        # the end user decides, with the memory warning attached.
        row = next(m for m in offered_models([], "qwen3:14b", _machine(8, disk_gb=500))
                   if m["id"] == "qwen3:30b-a3b-instruct-2507-q4_K_M")
        assert row["can_download"] and not row["fits_memory"]
        assert "RAM" in row["memory_note"] and row["disk_note"] is None

    def test_no_room_on_disk_is_the_one_thing_that_blocks_a_download(self):
        from backend.services.llm.catalogue import offered_models

        rows = offered_models([], "qwen3:14b", _machine(64, disk_gb=3))
        assert not any(m["can_download"] for m in rows)
        assert all(m["fits_memory"] and "free" in m["disk_note"] for m in rows)


class TestSettingsChangedMidRun:
    """Saving the Settings page while a CV was being read failed that CV."""

    def test_swapping_the_provider_leaves_a_call_in_flight_alone(self, monkeypatch, tmp_path):
        from backend.core import config
        from backend.services.llm import factory

        monkeypatch.setattr(config, "RUNTIME_SETTINGS_FILE", tmp_path / "settings.json")
        config.reset_settings_cache()
        factory.reset_provider()

        closed = []
        provider = factory.get_provider()
        monkeypatch.setattr(type(provider), "close", lambda self: closed.append(self.name))

        factory.reset_provider()  # what saving the LLM settings does
        assert closed == []  # the socket the worker is reading from stays open
        assert factory.get_provider() is not provider  # later calls get the new one
        config.reset_settings_cache()

    @pytest.mark.parametrize("broken", [
        httpx.ReadError("[WinError 10038] An operation was attempted on something that is not a socket"),
        httpx.RemoteProtocolError("server disconnected"),
    ])
    def test_a_connection_that_breaks_mid_request_is_retryable(self, broken):
        from backend.services.llm.base import LLMUnavailableError

        def handler(request):
            raise broken

        with pytest.raises(LLMUnavailableError, match="broke mid-request"):
            _ollama(handler).generate([ChatMessage("user", "hi")])


class TestModelCalls:
    def test_ollama_is_told_not_to_think(self):
        bodies = []

        def handler(request):
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"message": {"content": "{}"}, "done_reason": "stop"})

        provider = _ollama(handler)
        provider.generate([ChatMessage("user", "hi")])
        provider.generate_structured([ChatMessage("user", "hi")], json_schema={"type": "object"})
        assert [body["think"] for body in bodies] == [False, False]

    def test_a_reply_cut_off_at_the_limit_is_flagged(self):
        def handler(request):
            return httpx.Response(200, json={"message": {"content": "{"}, "done_reason": "length"})

        assert _ollama(handler).generate([ChatMessage("user", "hi")]).truncated

    @pytest.mark.parametrize(
        "model,switched",
        [("qwen3:8b", True), ("qwen3:14b", True), ("qwen3:4b-instruct-2507-q4_K_M", False), ("llama3.1:8b", False)],
    )
    def test_hybrid_qwen3_gets_the_no_think_switch(self, model, switched):
        messages = _without_thinking([ChatMessage("user", "Extract the CV.")], model)
        assert messages[-1].content.endswith("/no_think") is switched

    def test_a_cut_off_reply_is_asked_again_with_more_room(self):
        class CutOffOnce:
            def __init__(self):
                self.budgets = []

            def generate_structured(self, messages, *, json_schema, schema_name="", temperature=None,
                                    max_tokens=None, think=False):
                self.budgets.append(max_tokens)
                if len(self.budgets) == 1:
                    return LLMResponse(text='{"candidate": {"name": "Test', model="m", truncated=True)
                return LLMResponse(text=json.dumps(minimal_extraction()), model="m")

        provider = CutOffOnce()
        result = structured_call([ChatMessage("user", "cv")], CVExtraction, CV_JSON_SCHEMA, provider=provider)
        limit = get_settings().llm.max_output_tokens
        assert provider.budgets == [None, limit * 2]
        assert len(result.data.experience) == 2
        assert not result.warnings
