"""Model replies in the shapes weaker models really produce.

Each used to fail the whole CV, or silently lose part of it.
"""
from __future__ import annotations

import json
from datetime import date

import pytest

from backend.core.security import strip_html
from backend.models.entities import Candidate, Certification, DataQualityFlag, Education, Employment, Skill
from backend.schemas.cv import CV_JSON_SCHEMA, CVExtraction
from backend.services.extraction.pipeline import process_cv_file
from backend.services.llm.json_utils import extract_json
from tests.conftest import SAMPLE_CV_TEXT, minimal_extraction


class TestSectionShapes:
    @pytest.mark.parametrize("section", ["candidate", "professional", "skills"])
    def test_a_null_section_keeps_the_rest_of_the_cv(self, section):
        payload = minimal_extraction()
        payload[section] = None
        extraction = CVExtraction.model_validate(payload)
        assert len(extraction.experience) == 2

    @pytest.mark.parametrize("skills", [["Python", "SQL"], "Python, SQL"])
    def test_a_flat_skill_list_is_accepted(self, skills):
        payload = minimal_extraction()
        payload["skills"] = skills
        assert CVExtraction.model_validate(payload).skills.technical == ["Python", "SQL"]

    def test_education_and_certifications_written_as_strings_are_kept(self):
        payload = minimal_extraction()
        payload["education"] = ["MSc Data Science, University of Edinburgh, 2018"]
        payload["certifications"] = ["AWS Certified Data Analytics"]
        extraction = CVExtraction.model_validate(payload)
        assert extraction.education[0].degree.startswith("MSc Data Science")
        assert extraction.certifications[0].name == "AWS Certified Data Analytics"


class TestJsonRecovery:
    def test_doubled_commas_are_repaired(self):
        assert extract_json('{"a": 1,, "b": 2,}') == {"a": 1, "b": 2}

    def test_script_blocks_go_with_their_contents(self):
        assert strip_html("Jane <script>alert(1)</script>Doe") == "Jane Doe"


@pytest.fixture
def run(db, fake_provider, monkeypatch, tmp_path):
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction", lambda e, t=None: None
    )

    def process(payload):
        path = tmp_path / "cv.txt"
        path.write_text(SAMPLE_CV_TEXT, encoding="utf-8")
        fake_provider.responses = [json.dumps(payload)]
        outcome = process_cv_file(db, path, force_reprocess=True)
        db.commit()
        return outcome, db.query(Candidate).one()

    return process


class TestPipelineSafeguards:
    def test_a_repeated_role_is_listed_once(self, db, run):
        payload = minimal_extraction()
        payload["experience"] = [payload["experience"][0]] * 3
        _, candidate = run(payload)
        assert db.query(Employment).filter_by(candidate_id=candidate.id).count() == 1

    def test_a_future_role_is_flagged_as_future_not_reversed(self, db, run):
        payload = minimal_extraction()
        next_year = date.today().year + 1
        payload["experience"][1].update(start_date=f"January {next_year}", end_date=f"December {next_year}")
        _, candidate = run(payload)
        codes = {f.code for f in db.query(DataQualityFlag).filter_by(candidate_id=candidate.id)}
        assert "future_dates" in codes and "reversed_dates" not in codes

    def test_reaching_a_list_cap_is_reported(self, db, run):
        """A list that comes back exactly full was probably cut short."""
        cap = CV_JSON_SCHEMA["properties"]["experience"]["maxItems"]
        payload = minimal_extraction()
        role = payload["experience"][1]
        payload["experience"] = [
            dict(role, company=f"Company {i}", start_date=f"January {1990 + i}", end_date=f"December {1990 + i}")
            for i in range(cap)
        ]
        outcome, _ = run(payload)
        assert any(f"maximum of {cap} roles" in w for w in outcome.warnings)

    def test_a_full_certification_list_is_reported_too(self, db, run):
        cap = CV_JSON_SCHEMA["properties"]["certifications"]["maxItems"]
        payload = minimal_extraction()
        payload["certifications"] = [
            {"name": f"Certification {i}", "issuer": "Issuer", "year": 2020,
             "identifier": None, "evidence": None}
            for i in range(cap)
        ]
        outcome, _ = run(payload)
        assert any(f"maximum of {cap} certifications" in w for w in outcome.warnings)

    def test_bare_string_rows_reach_the_database(self, db, run):
        payload = minimal_extraction()
        payload["education"] = ["MSc Data Science, University of Edinburgh, 2018"]
        payload["certifications"] = ["AWS Certified Data Analytics"]
        payload["skills"] = "Python, SQL, Airflow"
        _, candidate = run(payload)
        assert db.query(Education).filter_by(candidate_id=candidate.id).count() == 1
        assert db.query(Certification).filter_by(candidate_id=candidate.id).count() == 1
        names = {s.name for s in db.query(Skill).filter_by(candidate_id=candidate.id)}
        assert {"Python", "SQL", "Airflow"} <= names
