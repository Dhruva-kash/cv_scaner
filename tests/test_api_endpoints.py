"""The HTTP surface, swept with hostile input.

The suite grew up around the extraction pipeline and touched five of the
forty-nine endpoints, which is where an unhandled error went unnoticed: a row id
beyond SQLite's signed 64-bit range reached the driver, raised OverflowError and
came back as a 500 from sixteen endpoints. A 500 is a defect whatever the input
was, so the sweep walks the application's own route table - a route added
tomorrow is covered the day it appears.
"""
from __future__ import annotations

import json
from typing import Dict, List, Tuple

import pytest
from fastapi.testclient import TestClient

from backend.api.schemas import SQLITE_MAX_ROW_ID
from backend.main import app
from backend.schemas.jd import JDExtraction
from backend.services.extraction.pipeline import process_cv_file
from backend.services.matching.service import save_job_description
from tests.conftest import minimal_extraction

# Starting the process is the one thing a test cannot do to itself.
SKIP_ROUTES = {("POST", "/api/system/shutdown")}

# Values to put in a path parameter. Every one of them should be refused, and
# none of them should raise.
HOSTILE_PATH_VALUES = [
    str(SQLITE_MAX_ROW_ID + 1),     # one past what SQLite can store
    "9" * 40,                       # far past it
    "0",
    "-1",
    "1.5",
    "abc",
    "../etc/passwd",
    "%00",
]

# Bodies for a write. All invalid: the sweep is about how failure is reported,
# and nothing here should start real work in the background.
HOSTILE_BODIES: List[object] = [
    None,                                   # not JSON at all
    {},
    {"unexpected_field": "x" * 100},
    {"ids": "not-a-list"},
    {"candidate_ids": [SQLITE_MAX_ROW_ID + 1]},
    {"job_id": SQLITE_MAX_ROW_ID + 1},
    {"query": "'; DROP TABLE candidates;--"},
    {"query": "<script>alert(1)</script>"},
    {"page": 10 ** 30},
    # A traversal attempt that cannot resolve onto a real tree: pointing it
    # at one makes the sweep walk the filesystem instead of testing the API.
    {"directory": "../../no-such-directory-qa"},
]

CV_TEXT = """Ada Lovelace
ada@example.com | +44 7700 900001 | London, UK

PROFESSIONAL SUMMARY
An engineer with several years of experience building and running data
pipelines for employers across the United Kingdom and further afield.

EXPERIENCE
Senior Data Engineer, Northgate Payments
March 2019 - Present
- Built the Python pipelines behind the settlement reports.
- Looked after the deployment pipeline and the on-call rota.

EDUCATION
MSc Data Science, University of Edinburgh, 2016

SKILLS
Python, SQL, AWS
"""


# Below this, something has stopped enumerating and these tests are checking
# almost nothing. FastAPI 0.165 wrapped included routers in objects that
# app.routes no longer flattens, which emptied this table: twenty tests stopped
# running and the suite reported no failure, only a smaller number.
_MINIMUM_ROUTES = 50


def route_table() -> List[Tuple[str, str]]:
    """Every method/path pair the application serves.

    Read from the OpenAPI schema rather than walking app.routes, because the
    schema is the published contract and does not change shape with the
    framework's internals.
    """
    paths = app.openapi()["paths"]
    pairs = {
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
        if path.startswith("/api") and method.upper() not in {"HEAD", "OPTIONS"}
    }
    found = sorted(pairs - SKIP_ROUTES)
    assert len(found) >= _MINIMUM_ROUTES, (
        f"only {len(found)} routes enumerated, expected at least {_MINIMUM_ROUTES}: "
        "the route table is no longer being read correctly, so the tests built "
        "from it are checking nothing."
    )
    return found


def parameterised_routes() -> List[Tuple[str, str]]:
    """Every route with something substituted into its path."""
    return [(method, path) for method, path in route_table() if "{" in path]


def id_routes() -> List[Tuple[str, str]]:
    """Only the routes that take a row id: /api/exports/{filename} is a name,
    not an id, and answers 404 rather than the 422 a bounded id gives."""
    return [
        (method, path)
        for method, path in parameterised_routes()
        if "_id}" in path
    ]


def fill(path: str, value: str) -> str:
    out = path
    while "{" in out:
        head, _, rest = out.partition("{")
        name, _, tail = rest.partition("}")
        out = f"{head}{value}{tail}"
    return out


@pytest.fixture
def client(temp_db) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def seeded(db, fake_provider, monkeypatch, tmp_path):
    """One real candidate and one real job, so the happy paths have something."""
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction",
        lambda extraction, text=None: None,
    )
    path = tmp_path / "ada.txt"
    path.write_text(CV_TEXT, encoding="utf-8")
    fake_provider.install(json.dumps(minimal_extraction()))
    outcome = process_cv_file(db, path)
    assert outcome.status == "success", outcome.message

    job = save_job_description(
        db,
        name="Data Engineer",
        raw_text="Python and SQL required.",
        extraction=JDExtraction(
            job_title="Data Engineer",
            seniority="Mid",
            required_skills=["Python", "SQL"],
            preferred_skills=["AWS"],
            minimum_experience_years=3.0,
            education_requirements=["Bachelor's degree"],
            industry_requirements=[],
            certifications=[],
            responsibilities=["Build data pipelines"],
        ),
    )
    db.commit()
    return {"candidate_id": outcome.candidate_id, "job_id": job.id}


class TestNothingAnswersWithAServerError:
    def test_every_id_route_refuses_a_hostile_id(self, client):
        """The sweep that found the OverflowError, kept as a test."""
        errors = []
        for method, path in parameterised_routes():
            for value in HOSTILE_PATH_VALUES:
                url = fill(path, value)
                response = client.request(
                    method, url, json={} if method in {"POST", "PUT", "PATCH"} else None
                )
                if response.status_code == 500:
                    errors.append(f"{method} {url} -> {response.status_code} "
                                  f"{response.text[:120]}")
        assert errors == [], "\n".join(errors)

    def test_every_write_refuses_a_hostile_body(self, client):
        errors = []
        for method, path in route_table():
            if method == "GET":
                continue
            url = fill(path, "1")
            for body in HOSTILE_BODIES:
                if body is None:
                    response = client.request(method, url, content=b"{not json")
                else:
                    response = client.request(method, url, json=body)
                # A 503 (no model server) or 409 (a job is running) is a
                # deliberate answer; only a 500 is an unhandled error.
                if response.status_code == 500:
                    errors.append(f"{method} {url} {json.dumps(body)[:60]} -> "
                                  f"{response.status_code} {response.text[:120]}")
        assert errors == [], "\n".join(errors)

    def test_every_read_answers_on_an_empty_database(self, client):
        """No endpoint may depend on there being data to show."""
        errors = []
        for method, path in route_table():
            if method != "GET" or "{" in path:
                continue
            response = client.get(path)
            if response.status_code == 500:
                errors.append(f"GET {path} -> {response.status_code} {response.text[:120]}")
        assert errors == [], "\n".join(errors)


class TestARowIdOutsideSqlitesRange:
    """SQLite stores a row id as a signed 64-bit integer. A larger one reached
    the driver and raised OverflowError, which the global handler reported as a
    500; it is a bad request, so the bound belongs on the parameter."""

    @pytest.mark.parametrize("method,path", id_routes())
    def test_it_is_a_bad_request_in_the_path(self, client, method, path):
        url = fill(path, str(SQLITE_MAX_ROW_ID + 1))
        response = client.request(
            method, url, json={} if method in {"POST", "PUT", "PATCH"} else None
        )
        assert response.status_code == 422, f"{method} {url} -> {response.status_code}"

    def test_the_largest_storable_id_is_accepted_and_simply_not_found(self, client):
        response = client.get(f"/api/candidates/{SQLITE_MAX_ROW_ID}")
        assert response.status_code == 404

    @pytest.mark.parametrize("value", ["0", "-1"])
    def test_an_id_below_one_is_a_bad_request(self, client, value):
        assert client.get(f"/api/candidates/{value}").status_code == 422

    def test_it_is_a_bad_request_in_a_body(self, client):
        response = client.post(
            "/api/candidates/compare",
            json={"candidate_ids": [1, SQLITE_MAX_ROW_ID + 1]},
        )
        assert response.status_code == 422

    def test_it_is_a_bad_request_in_a_query_string(self, client):
        response = client.get(f"/api/dashboard?job_id={SQLITE_MAX_ROW_ID + 1}")
        assert response.status_code == 422

    def test_a_page_number_that_would_overflow_the_offset_is_refused(self, client):
        """The page size is clamped in search.py; the page number was not, and
        it is multiplied by the size to make an OFFSET."""
        response = client.post("/api/candidates/search", json={"page": 10 ** 30})
        assert response.status_code == 422


class TestTheReadsARecruiterActuallyMakes:
    """Happy-path cover for endpoints the suite never called."""

    def test_the_dashboard_answers(self, client, seeded):
        response = client.get("/api/dashboard")
        assert response.status_code == 200
        assert response.json()["kpis"]["total_candidates"] == 1

    def test_a_candidate_is_reachable_by_id(self, client, seeded):
        response = client.get(f"/api/candidates/{seeded['candidate_id']}")
        assert response.status_code == 200
        # The document is the authority on contact details, so the address in
        # the CV text wins over the one the model reported.
        assert response.json()["overview"]["email"] == "ada@example.com"

    def test_the_candidate_list_answers(self, client, seeded):
        response = client.post("/api/candidates/search", json={})
        assert response.status_code == 200
        assert response.json()["total"] == 1

    def test_the_cv_text_is_reachable(self, client, seeded):
        response = client.get(f"/api/candidates/{seeded['candidate_id']}/text")
        assert response.status_code == 200
        assert "Ada Lovelace" in response.json()["text"]

    def test_the_job_list_answers(self, client, seeded):
        response = client.get("/api/jobs")
        assert response.status_code == 200
        assert any(job["name"] == "Data Engineer" for job in response.json()["jobs"])

    def test_a_job_is_reachable_by_id(self, client, seeded):
        response = client.get(f"/api/jobs/{seeded['job_id']}")
        assert response.status_code == 200

    def test_an_unknown_candidate_is_a_not_found(self, client, seeded):
        assert client.get("/api/candidates/999999").status_code == 404

    def test_an_unknown_job_is_a_not_found(self, client, seeded):
        assert client.get("/api/jobs/999999").status_code == 404


class TestTheErrorBody:
    def test_a_bad_request_says_what_was_wrong_without_internals(self, client):
        response = client.get(f"/api/candidates/{SQLITE_MAX_ROW_ID + 1}")
        body = response.text
        for leak in ("Traceback", "sqlalchemy", "C:\\", "site-packages"):
            assert leak not in body, f"{leak} appears in the error body"


class TestWhoMayAddressTheApplication:
    """Binding to 127.0.0.1 does not settle who may talk to the server.

    A page on any site can point a name it controls at 127.0.0.1 and then reach
    this API as its own origin - DNS rebinding - and there is no login in the
    way. The browser sets the Host header from the name in the URL, which is
    what gives the attempt away.
    """

    def test_a_foreign_host_is_refused(self, client):
        response = client.get("/api/system/health", headers={"Host": "rebind.attacker.example"})
        assert response.status_code == 400, response.text

    def test_candidate_data_is_not_served_to_a_foreign_host(self, client):
        response = client.post(
            "/api/candidates/search", json={"page": 1},
            headers={"Host": "rebind.attacker.example"},
        )
        assert response.status_code == 400, response.text

    @pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.0.0.1:8742", "localhost:9000"])
    def test_this_machine_is_allowed_on_any_port(self, client, host):
        response = client.get("/api/system/health", headers={"Host": host})
        assert response.status_code == 200, response.text

    def test_the_packaged_build_trusts_no_development_host(self):
        from backend.main import allowed_hosts

        assert "testserver" not in allowed_hosts(frozen=True)
        assert "127.0.0.1" in allowed_hosts(frozen=True)
        # Outside the package the test client has to be able to reach it.
        assert "testserver" in allowed_hosts(frozen=False)

    def test_the_packaged_build_allows_no_browser_origin(self):
        from backend.main import cors_origins

        assert cors_origins(frozen=True) == []
        assert "http://localhost:5173" in cors_origins(frozen=False)


class TestSecurityHeaders:
    def test_every_response_carries_them(self, client):
        headers = client.get("/api/system/health").headers
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["Referrer-Policy"] == "no-referrer"

    def test_the_policy_stops_scripts_but_allows_the_ui_its_inline_styles(self, client):
        policy = client.get("/api/system/health").headers["Content-Security-Policy"]
        assert "default-src 'self'" in policy
        assert "script-src 'self'" in policy
        assert "object-src 'none'" in policy
        assert "frame-ancestors 'none'" in policy
        # The interface writes inline style attributes into the markup it
        # builds, so those stay allowed; scripts, which is where injected CV
        # text could do harm, do not.
        assert "style-src 'self' 'unsafe-inline'" in policy
        assert "script-src 'self' 'unsafe-inline'" not in policy
