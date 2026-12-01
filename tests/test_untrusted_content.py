"""Nothing a candidate writes may reach the page as markup.

Every extracted field was stripped where it was read except skills, whose name
and evidence came straight through - and from there into the dashboard's chart
labels. A skill arrives from four places: the model's answer, parentheses
inside it, the CV's own languages section and the CV's own skills list. The last
two are document text, which can hold "<iframe ...>" as literal characters, so
the strip belongs where all four meet.
"""
from __future__ import annotations

import json
from typing import Iterator, Tuple

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.models.entities import Candidate
from backend.services.extraction.pipeline import process_cv_file
from tests.conftest import minimal_extraction

PAYLOADS = {
    "name": "<img src=x onerror=alert(1)>Eve",
    "company": "<svg/onload=alert(3)>Acme",
    "job_title": "</td></tr><script>alert(4)</script>",
    "skill": "<iframe src=javascript:alert(5)>",
    "responsibility": "Ran <b>ops</b> and <script>alert(6)</script>",
    "institution": "<a href=javascript:alert(7)>Uni</a>",
}

# Anything here in an API response means markup survived the pipeline.
MARKERS = ("<script", "<img", "<svg", "<iframe", "onerror", "onload",
           "javascript:", "</td>", "<a href", "<b>")

CV_TEMPLATE = """{name}
eve@example.com | +47 400 00 000 | Oslo, Norway

PROFESSIONAL SUMMARY
An engineer with several years of experience building and running backend
services for employers across the Nordic region and further afield.

EXPERIENCE
{job_title}, {company}
January 2020 - Present
- {responsibility}
- Looked after the deployment pipeline and the on-call rota.

EDUCATION
BSc Something, {institution}, 2019

SKILLS
{skills}
"""


def walk(node, trail: str = "") -> Iterator[Tuple[str, str, list]]:
    """Every string in a response that still carries markup."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from walk(value, f"{trail}.{key}" if trail else key)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from walk(value, f"{trail}[{index}]")
    elif isinstance(node, str):
        hits = [marker for marker in MARKERS if marker.lower() in node.lower()]
        if hits:
            yield trail, node, hits


def _payload(skill: str) -> dict:
    payload = minimal_extraction()
    payload["candidate"].update(name=PAYLOADS["name"], email="eve@example.com",
                                location="Oslo, Norway", linkedin="javascript:alert(9)")
    payload["professional"].update(current_job_title=PAYLOADS["job_title"],
                                   current_company=PAYLOADS["company"],
                                   professional_summary=f"A candidate. {PAYLOADS['responsibility']}")
    payload["experience"] = [{
        "company": PAYLOADS["company"], "job_title": PAYLOADS["job_title"], "location": None,
        "start_date": "January 2020", "end_date": None, "is_current": True, "industry": None,
        "responsibilities": [PAYLOADS["responsibility"]], "achievements": [], "evidence": None,
    }]
    payload["education"] = [{
        "degree": "BSc Something", "specialization": None,
        "institution": PAYLOADS["institution"], "location": None,
        "start_year": 2016, "graduation_year": 2019, "grade": None, "evidence": None,
    }]
    payload["skills"] = {"technical": [skill, "Python"]}
    payload["certifications"] = []
    return payload


def _read(db, fake_provider, monkeypatch, tmp_path, *, model_skill: str, cv_skill: str):
    """Read one CV whose skill is hostile in the model's answer, the text, or both."""
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction",
        lambda extraction, text=None: None,
    )
    path = tmp_path / "eve.txt"
    path.write_text(CV_TEMPLATE.format(skills=f"{cv_skill}, Python", **PAYLOADS),
                    encoding="utf-8")
    fake_provider.install(json.dumps(_payload(model_skill)))
    outcome = process_cv_file(db, path)
    assert outcome.status == "success", outcome.message
    db.commit()
    return db.get(Candidate, outcome.candidate_id)


class TestASkillCarryingMarkup:
    def test_the_model_s_answer_is_stripped(self, db, fake_provider, monkeypatch, tmp_path):
        candidate = _read(db, fake_provider, monkeypatch, tmp_path,
                          model_skill=PAYLOADS["skill"], cv_skill="Python")
        for skill in candidate.skills:
            assert "<" not in skill.name, skill.name
            assert "<" not in (skill.evidence or "")

    def test_the_cv_s_own_skills_list_is_stripped(self, db, fake_provider, monkeypatch, tmp_path):
        """Document text, not the model: the path the first fix missed."""
        candidate = _read(db, fake_provider, monkeypatch, tmp_path,
                          model_skill="Python", cv_skill=PAYLOADS["skill"])
        for skill in candidate.skills:
            assert "<" not in skill.name, skill.name
            assert "<" not in (skill.evidence or "")

    def test_a_tag_is_not_kept_as_a_skill_of_its_own(self, db, fake_provider, monkeypatch,
                                                     tmp_path):
        candidate = _read(db, fake_provider, monkeypatch, tmp_path,
                          model_skill=PAYLOADS["skill"], cv_skill=PAYLOADS["skill"])
        names = {skill.name.lower() for skill in candidate.skills}
        assert not any("iframe" in name or "javascript" in name for name in names), names

    def test_the_real_skill_beside_it_survives(self, db, fake_provider, monkeypatch, tmp_path):
        """Stripping must not cost the candidate the skill they actually listed."""
        candidate = _read(db, fake_provider, monkeypatch, tmp_path,
                          model_skill=PAYLOADS["skill"], cv_skill=PAYLOADS["skill"])
        assert "python" in {skill.name.lower() for skill in candidate.skills}


class TestWhatTheApiHandsThePage:
    @pytest.fixture
    def hostile_candidate(self, db, fake_provider, monkeypatch, tmp_path):
        return _read(db, fake_provider, monkeypatch, tmp_path,
                     model_skill=PAYLOADS["skill"], cv_skill=PAYLOADS["skill"])

    def test_the_candidate_detail_carries_no_markup(self, hostile_candidate):
        client = TestClient(app)
        response = client.get(f"/api/candidates/{hostile_candidate.id}")
        assert response.status_code == 200
        found = list(walk(response.json()))
        assert found == [], [(trail, hits) for trail, _, hits in found]

    def test_the_dashboard_chart_labels_carry_no_markup(self, hostile_candidate):
        """top_skills[].label is where a hostile skill name used to end up."""
        client = TestClient(app)
        response = client.get("/api/dashboard")
        assert response.status_code == 200
        found = list(walk(response.json()))
        assert found == [], [(trail, hits) for trail, _, hits in found]

    def test_the_raw_cv_text_is_returned_verbatim(self, hostile_candidate):
        """By design, and not a defect: this endpoint exists to show the document
        exactly as it was written, and the page renders it escaped. Stripping it
        would quietly change what the recruiter is shown."""
        client = TestClient(app)
        response = client.get(f"/api/candidates/{hostile_candidate.id}/text")
        assert response.status_code == 200
        assert PAYLOADS["name"] in response.json()["text"]

    def test_a_hostile_url_is_not_stored(self, hostile_candidate):
        """linkedin was "javascript:alert(9)"; validate_url refuses it."""
        assert hostile_candidate.linkedin is None
