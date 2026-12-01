"""Saved Settings-page values: only real choices persist, so better defaults reach old installs."""
from __future__ import annotations

import json

import pytest

from backend.core import config
from backend.core.config import AppSettings, get_settings, reset_settings_cache, update_settings


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(config, "RUNTIME_SETTINGS_FILE", path)
    reset_settings_cache()
    yield path
    reset_settings_cache()


def llm_section(**changes):
    """What the Settings page sends: every LLM field, whether changed or not."""
    section = AppSettings().llm.model_dump()
    section.pop("api_key", None)
    section.update(changes)
    return {"llm": section}


def test_saving_a_section_keeps_only_what_changed(settings_file):
    update_settings(llm_section(temperature=0.2))
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored["llm"] == {"temperature": 0.2, "model": AppSettings().llm.model}
    assert stored["settings_format"] == config.SETTINGS_FORMAT


def test_a_field_left_alone_follows_a_later_default(settings_file, monkeypatch):
    update_settings(llm_section(temperature=0.2))
    monkeypatch.setenv("LLM_TIMEOUT", "9999")  # stands in for a new release's default
    reset_settings_cache()
    assert get_settings().llm.timeout_seconds == 9999
    assert get_settings().llm.temperature == 0.2


def test_a_deliberate_value_survives(settings_file):
    update_settings(llm_section(timeout_seconds=3600, context_length=8192))
    reset_settings_cache()
    assert get_settings().llm.timeout_seconds == 3600
    assert get_settings().llm.context_length == 8192


def test_an_old_file_no_longer_pins_old_defaults(settings_file):
    # Written by an earlier release when the recruiter only changed the model.
    settings_file.write_text(json.dumps({
        "llm": {"model": "qwen3:8b", "timeout_seconds": 180, "context_length": 8192,
                "base_url": "http://gpu-box:11434/v1"},
        "ats": {"thresholds": {"strong_match": 85}},
        "processing": {"concurrency": 2},
    }), encoding="utf-8")
    reset_settings_cache()

    settings = get_settings()
    defaults = AppSettings()
    assert settings.llm.timeout_seconds == defaults.llm.timeout_seconds
    assert settings.llm.context_length == defaults.llm.context_length
    assert settings.processing.concurrency == defaults.processing.concurrency
    # Real choices stay.
    assert settings.llm.model == "qwen3:8b"
    assert settings.llm.base_url == "http://gpu-box:11434/v1"
    assert settings.ats.thresholds.strong_match == 85


def test_the_next_save_rewrites_an_old_file_cleanly(settings_file):
    settings_file.write_text(json.dumps({"llm": {"model": "qwen3:14b", "timeout_seconds": 1800}}),
                             encoding="utf-8")
    reset_settings_cache()
    update_settings({"ats": {"thresholds": {"strong_match": 85}}})
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored["llm"] == {"model": "qwen3:14b"}
    assert stored["ats"] == {"thresholds": {"strong_match": 85}}


def test_the_chosen_model_is_kept_even_when_it_is_the_fallback(settings_file):
    # Leaving it out would let the launcher swap in its own recommendation.
    update_settings(llm_section())
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored["llm"] == {"model": AppSettings().llm.model}


class TestScoringWeightsAreValidated:
    """A weight that cannot mean anything should be refused where it is set.

    A negative weight was accepted and the API answered 200, which leaves a
    ranking that looks ordinary and is not.
    """

    def test_a_negative_weight_is_refused(self):
        import pytest as _pytest
        from pydantic import ValidationError

        from backend.core.config import ATSWeights

        with _pytest.raises(ValidationError):
            ATSWeights(skills=-50)

    def test_all_weights_at_zero_is_refused(self):
        import pytest as _pytest
        from pydantic import ValidationError

        from backend.core.config import ATSWeights

        with _pytest.raises(ValidationError):
            ATSWeights(skills=0, experience=0, seniority=0,
                       education=0, industry=0, certifications=0)

    def test_ordinary_weights_are_accepted(self):
        from backend.core.config import ATSWeights

        weights = ATSWeights(skills=40, experience=30, seniority=10,
                             education=10, industry=5, certifications=5)
        assert sum(weights.as_dict().values()) == 100
