"""LLM output handling: JSON recovery, schema validation, repair and no-hallucination rules."""
from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from backend.schemas.cv import CV_JSON_SCHEMA, CVExtraction, clean_str, clean_str_list
from backend.schemas.jd import JDExtraction, SearchFilters
from backend.services.llm.base import ChatMessage, StructuredOutputError
from backend.services.llm.factory import structured_call
from backend.services.llm.json_utils import (
    coerce_to_schema_shape,
    extract_json,
    strip_thinking,
)
from tests.conftest import FakeProvider, minimal_extraction


class TestJsonRecovery:
    def test_plain_json(self):
        assert extract_json('{"a": 1}') == {"a": 1}

    def test_markdown_fence(self):
        assert extract_json('Here you go:\n```json\n{"a": 1}\n```\nHope that helps') == {"a": 1}

    def test_prose_around_the_object(self):
        assert extract_json('Sure! {"a": 1} Let me know if you need more.') == {"a": 1}

    def test_thinking_block_is_removed(self):
        text = '<think>Let me consider the CV carefully.</think>\n{"a": 1}'
        assert extract_json(text) == {"a": 1}

    def test_unclosed_thinking_block(self):
        assert strip_thinking('<think>reasoning that never ends') == ''

    def test_python_literals_are_repaired(self):
        assert extract_json('{"a": None, "b": True, "c": False}') == {"a": None, "b": True, "c": False}

    def test_trailing_comma_is_repaired(self):
        assert extract_json('{"a": 1, "b": 2,}') == {"a": 1, "b": 2}

    def test_smart_quotes_are_repaired(self):
        assert extract_json('{“a”: 1}') == {"a": 1}

    def test_truncated_output_is_closed(self):
        # A response cut off by the token limit still yields what was completed.
        recovered = extract_json('{"candidate": {"name": "Jane", "email": "j@e.co"')
        assert recovered["candidate"]["name"] == "Jane"

    def test_braces_inside_strings_do_not_confuse_the_scanner(self):
        assert extract_json('{"note": "uses {braces} inside"}')["note"] == "uses {braces} inside"

    def test_single_element_array_is_unwrapped(self):
        assert extract_json('[{"a": 1}]') == {"a": 1}

    def test_envelope_key_is_unwrapped(self):
        assert coerce_to_schema_shape({"result": {"a": 1}}) == {"a": 1}
        # A real single-key payload is left alone.
        assert coerce_to_schema_shape({"candidate": {"a": 1}}) == {"candidate": {"a": 1}}

    @pytest.mark.parametrize("bad", ["", "   ", "I cannot help with that.", "no json here"])
    def test_unrecoverable_input_raises(self, bad):
        with pytest.raises(ValueError):
            extract_json(bad)


class TestPlaceholderHandling:
    @pytest.mark.parametrize(
        "raw", ["Not Found", "not mentioned", "N/A", "NA", "none", "null", "-", "Unknown", ""]
    )
    def test_placeholders_become_none(self, raw):
        assert clean_str(raw) is None

    def test_real_values_survive(self):
        assert clean_str("  Senior   Engineer  ") == "Senior Engineer"

    def test_list_cleanup_deduplicates_and_splits(self):
        assert clean_str_list("Python; SQL; Python") == ["Python", "SQL"]
        assert clean_str_list(["Python", "N/A", "", None, "SQL"]) == ["Python", "SQL"]

    def test_dict_items_in_a_list_are_unwrapped(self):
        assert clean_str_list([{"name": "Python"}, {"value": "SQL"}]) == ["Python", "SQL"]


class TestSchemaValidation:
    def test_valid_payload(self):
        extraction = CVExtraction.model_validate(minimal_extraction())
        assert extraction.candidate.name == "Test Candidate"
        assert len(extraction.experience) == 2
        assert extraction.skills.total() == 9

    def test_empty_payload_validates_but_has_no_content(self):
        extraction = CVExtraction.model_validate({})
        assert extraction.has_minimum_content() is False

    def test_one_malformed_row_does_not_fail_the_whole_cv(self):
        payload = minimal_extraction()
        payload["experience"].append({"company": None, "job_title": None})  # no content
        payload["experience"].append("this is not an object")
        extraction = CVExtraction.model_validate(payload)
        # The two good rows survive; the malformed ones are dropped.
        assert len(extraction.experience) == 2

    def test_invented_email_shape_is_rejected(self):
        payload = minimal_extraction()
        payload["candidate"]["email"] = "definitely not an email"
        assert CVExtraction.model_validate(payload).candidate.email is None

    def test_implausible_experience_is_rejected(self):
        payload = minimal_extraction()
        payload["professional"]["total_experience_years"] = 250
        assert CVExtraction.model_validate(payload).professional.total_experience_years is None

    @pytest.mark.parametrize(
        "raw,expected", [("6+ years", 6.0), ("6.5", 6.5), (7, 7.0), ("about 8 years", 8.0), ("N/A", None)]
    )
    def test_experience_string_forms(self, raw, expected):
        payload = minimal_extraction()
        payload["professional"]["total_experience_years"] = raw
        assert CVExtraction.model_validate(payload).professional.total_experience_years == expected

    def test_present_end_date_sets_the_current_flag(self):
        payload = minimal_extraction()
        payload["experience"][0] = {
            "company": "X", "job_title": "Dev", "start_date": "2020",
            "end_date": "Present", "is_current": False,
        }
        role = CVExtraction.model_validate(payload).experience[0]
        assert role.is_current is True and role.end_date is None

    def test_implausible_years_are_dropped(self):
        payload = minimal_extraction()
        payload["education"][0]["graduation_year"] = 1832
        assert CVExtraction.model_validate(payload).education[0].graduation_year is None

    def test_confidence_is_clamped(self):
        payload = minimal_extraction()
        payload["evidence"] = [{"field": "x", "value": "y", "evidence": "z", "confidence": 93}]
        assert CVExtraction.model_validate(payload).evidence[0].confidence == 0.93

    def test_extra_keys_are_ignored_not_stored(self):
        payload = minimal_extraction()
        payload["candidate"]["gender"] = "female"
        payload["candidate"]["age"] = 34
        extraction = CVExtraction.model_validate(payload)
        assert not hasattr(extraction.candidate, "gender")
        assert "gender" not in extraction.model_dump()["candidate"]


class TestJsonSchemaShape:
    def test_every_nested_object_requires_its_keys(self):
        # Without `required`, a constrained model omits fields entirely.
        for key in ("candidate", "professional", "skills"):
            assert CV_JSON_SCHEMA["properties"][key]["required"]

    def test_arrays_are_bounded(self):
        # Unbounded arrays let a small model pad output for thousands of tokens.
        for key in ("education", "experience", "certifications"):
            assert CV_JSON_SCHEMA["properties"][key]["maxItems"] > 0

    def test_the_model_is_not_asked_to_quote_the_cv_back(self):
        # Quoting was a fifth of the answer, and the quotes are located in code.
        assert "evidence" not in CV_JSON_SCHEMA["properties"]
        assert "potential_gaps" not in CV_JSON_SCHEMA["properties"]
        assert "evidence" not in CV_JSON_SCHEMA["required"]

    def test_nullable_types_allow_not_found(self):
        name = CV_JSON_SCHEMA["properties"]["candidate"]["properties"]["name"]
        assert "null" in name["type"]


class TestTheModelStaysLoaded:
    def test_every_chat_asks_ollama_to_keep_the_model(self):
        """Reloading this model costs close to two minutes on a CPU."""
        import inspect

        from backend.services.llm import ollama

        source = inspect.getsource(ollama.OllamaProvider._native_chat)
        assert '"keep_alive"' in source


class TestStructuredCall:
    def test_first_attempt_success(self):
        provider = FakeProvider([json.dumps(minimal_extraction())])
        result = structured_call(
            [ChatMessage(role="user", content="x")], CVExtraction, CV_JSON_SCHEMA,
            provider=provider, max_attempts=2,
        )
        assert result.attempts == 1
        assert result.repaired is False
        assert result.data.candidate.name == "Test Candidate"

    def test_repair_round_trip(self):
        provider = FakeProvider(["I am not going to answer that.", json.dumps(minimal_extraction())])
        result = structured_call(
            [ChatMessage(role="user", content="x")], CVExtraction, CV_JSON_SCHEMA,
            provider=provider, max_attempts=2,
        )
        assert result.attempts == 2
        assert result.repaired is True
        # The repair prompt keeps the original messages and appends a correction.
        assert len(provider.calls[1]) > len(provider.calls[0])

    def test_gives_up_after_the_attempt_budget(self):
        provider = FakeProvider(["not json at all"])
        with pytest.raises(StructuredOutputError) as exc:
            structured_call(
                [ChatMessage(role="user", content="x")], CVExtraction, CV_JSON_SCHEMA,
                provider=provider, max_attempts=2,
            )
        assert "after 2 attempts" in str(exc.value)

    def test_a_transport_failure_is_not_retried_by_rephrasing(self):
        from backend.services.llm.base import LLMUnavailableError

        class Offline(FakeProvider):
            def generate_structured(self, *args, **kwargs):
                raise LLMUnavailableError("server offline")

        with pytest.raises(StructuredOutputError) as exc:
            structured_call(
                [ChatMessage(role="user", content="x")], CVExtraction, CV_JSON_SCHEMA,
                provider=Offline(), max_attempts=3,
            )
        assert "offline" in str(exc.value)


class TestJobDescriptionSchema:
    def test_seniority_is_normalised(self):
        assert JDExtraction.model_validate({"seniority": "senior level"}).seniority == "Senior"
        assert JDExtraction.model_validate({"seniority": "Team Lead"}).seniority == "Manager"

    def test_experience_forms(self):
        assert JDExtraction.model_validate(
            {"minimum_experience_years": "5+ years"}
        ).minimum_experience_years == 5.0
        assert JDExtraction.model_validate({}).minimum_experience_years == 0.0

    def test_skills_are_deduplicated(self):
        jd = JDExtraction.model_validate({"required_skills": ["Python", "python", "SQL"]})
        assert len(jd.required_skills) == 2


class TestSearchFilters:
    def test_empty_filters_detected(self):
        assert SearchFilters().is_empty() is True
        assert SearchFilters(skills=["Python"]).is_empty() is False

    def test_score_is_clamped(self):
        assert SearchFilters(minimum_score=150).minimum_score == 100.0
        assert SearchFilters(minimum_score=-10).minimum_score == 0.0

    def test_no_protected_characteristic_field_exists(self):
        # A query mentioning a protected attribute has nowhere to land.
        forbidden = {"gender", "age", "race", "religion", "nationality", "marital_status",
                     "disability", "photo", "ethnicity"}
        assert not (set(SearchFilters.model_fields) & forbidden)

    def test_match_all_parsing(self):
        assert SearchFilters(skills_match_all="and").skills_match_all is True
        assert SearchFilters(skills_match_all=None).skills_match_all is False
