"""Removing a candidate: what goes, what stays, and why a folder run does not bring them back."""
from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.models.entities import (
    AuditLog,
    Candidate,
    DuplicatePair,
    Employment,
    ProcessingJob,
    ProcessingLog,
    RemovedFile,
    SourceDocument,
)
from backend.services.extraction.pipeline import process_cv_file
from tests.conftest import SAMPLE_CV_TEXT, minimal_extraction


@pytest.fixture
def client(temp_db):
    # Not used as a context manager, so the app's startup jobs do not run.
    return TestClient(app)


@pytest.fixture
def add_cv(db, tmp_path, fake_provider, monkeypatch):
    """Process a CV file with a canned model answer; returns (path, candidate)."""
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction", lambda e, t=None: None
    )

    def add(name="priya_cv.txt", extra=""):
        path = tmp_path / name
        path.write_text(SAMPLE_CV_TEXT + extra, encoding="utf-8")
        fake_provider.responses = [json.dumps(minimal_extraction())]
        outcome = process_cv_file(db, path)
        db.commit()
        return path, db.get(Candidate, outcome.candidate_id)

    add.provider = fake_provider
    return add


def test_removing_a_candidate_takes_their_cv_data_with_it(db, client, add_cv):
    path, candidate = add_cv()
    code = candidate.candidate_code
    response = client.delete(f"/api/candidates/{candidate.id}")
    assert response.status_code == 200

    db.expire_all()
    assert db.query(Candidate).count() == 0
    assert db.query(Employment).count() == 0
    assert db.query(SourceDocument).count() == 0  # the stored CV text too
    assert [r.file_hash for r in db.query(RemovedFile)] == [hashlib.sha256(path.read_bytes()).hexdigest()]
    assert path.exists()  # in a folder of the recruiter's own: left alone
    assert "Left where it is" in response.json()["message"]
    audit = db.query(AuditLog).filter_by(action="removed").one()
    assert audit.detail == {"candidate_code": code}  # no name kept


def test_a_folder_run_does_not_bring_a_removed_cv_back(db, client, add_cv, fake_provider):
    path, candidate = add_cv()
    client.delete(f"/api/candidates/{candidate.id}")
    calls = len(fake_provider.calls)

    db.expire_all()
    outcome = process_cv_file(db, path)
    assert (outcome.status, outcome.stage) == ("skipped", "removed")
    assert "Upload it again" in outcome.warnings[0]
    assert len(fake_provider.calls) == calls  # the model was not asked again
    assert db.query(Candidate).count() == 0


def test_uploading_a_removed_cv_again_brings_it_back(db, client, add_cv, fake_provider):
    import time

    path, candidate = add_cv()
    client.delete(f"/api/candidates/{candidate.id}")
    db.expunge_all()

    fake_provider.responses = [json.dumps(minimal_extraction())]
    response = client.post("/api/processing/upload", files={"files": (path.name, path.read_bytes(), "text/plain")})
    body = response.json()
    assert response.status_code == 200 and body["saved_count"] == 1
    assert body["job_id"]  # the upload reads what it saves, with no second click

    # Wait for this job to reach a terminal state, read from the database.
    # Waiting on the runner's list of working jobs instead made this test fail
    # about one run in six: the list is in-process and global, so it is empty
    # in the moment between the upload returning and the worker registering -
    # the wait ended before the work began - and a job left over from another
    # test could keep it occupied with something else entirely.
    deadline = time.time() + 60
    status = None
    while time.time() < deadline:
        db.expire_all()
        job = db.get(ProcessingJob, body["job_id"])
        status = job.status if job else None
        if status in {"completed", "failed", "cancelled"}:
            break
        time.sleep(0.05)
    assert status == "completed", f"the upload job ended as {status!r}"

    db.expire_all()
    assert db.query(RemovedFile).count() == 0  # the tombstone is gone
    assert db.query(Candidate).count() == 1    # and the candidate is back


def test_the_selected_candidates_are_removed_together(db, client, add_cv):
    _, first = add_cv("a.txt")
    _, second = add_cv("b.txt", extra="\nReferences on request.\n")
    _, kept = add_cv("c.txt", extra="\nAvailable immediately.\n")

    response = client.post("/api/candidates/bulk-remove", json={"candidate_ids": [first.id, second.id]})
    assert response.status_code == 200
    assert response.json()["removed"] == 2

    db.expire_all()
    assert [c.id for c in db.query(Candidate)] == [kept.id]


def test_removal_clears_duplicate_pairs_and_the_files_name_in_the_log(db, client, add_cv):
    _, first = add_cv("a.txt")
    _, second = add_cv("b.txt", extra="\nReferences on request.\n")
    db.add(DuplicatePair(candidate_a_id=first.id, candidate_b_id=second.id, similarity=97.0))
    db.add(ProcessingLog(filename="priya_sharma_cv.pdf", file_path="C:/cvs/priya_sharma_cv.pdf",
                         candidate_id=first.id, status="success"))
    db.commit()

    client.delete(f"/api/candidates/{first.id}")

    db.expire_all()
    assert db.query(DuplicatePair).count() == 0
    log = db.query(ProcessingLog).filter_by(status="success").one()
    assert (log.filename, log.file_path, log.candidate_id) == ("(removed CV)", None, None)


def test_a_removed_candidates_code_is_never_given_to_someone_else(db, client, add_cv):
    _, first = add_cv("a.txt")
    _, newest = add_cv("b.txt", extra="\nReferences on request.\n")
    removed_code = newest.candidate_code
    client.delete(f"/api/candidates/{newest.id}")
    db.expunge_all()  # the row id is reused; the test session must not hold the old object

    _, arrival = add_cv("c.txt", extra="\nAvailable immediately.\n")
    assert arrival.candidate_code != removed_code
    assert arrival.candidate_code == "CAND-00003"


def test_a_cv_the_app_copied_in_is_deleted_with_the_candidate(db, client, add_cv, tmp_path, monkeypatch):
    """Files the app holds in its own CV folder go when the candidate goes."""
    from backend.core.config import reset_settings_cache
    from backend.services.extraction.cover_letters import attach_pending_letters
    from backend.services.extraction.pipeline import process_cv_file

    store = tmp_path / "cv_store" / "uploads"
    store.mkdir(parents=True)
    monkeypatch.setenv("CV_DIRECTORY", str(tmp_path / "cv_store"))
    reset_settings_cache()

    cv = store / "CV william.txt"
    cv.write_text(SAMPLE_CV_TEXT, encoding="utf-8")
    letter = store / "Cover Letter william.txt"
    letter.write_text(
        "Dear Hiring Manager,\n\nI am applying.\n\ntest.candidate@example.com\n", encoding="utf-8"
    )

    add_cv.provider.responses = [json.dumps(minimal_extraction())]
    outcome = process_cv_file(db, cv)
    add_cv.provider.responses = [json.dumps({"position_applied": None, "company_applied_to": "PLM Nordic",
                                             "summary": None, "key_points": []})]
    process_cv_file(db, letter)
    attach_pending_letters(db)
    db.commit()

    response = client.delete(f"/api/candidates/{outcome.candidate_id}")
    assert response.status_code == 200
    message = response.json()["message"]
    assert "Deleted from the CV folder" in message
    assert not cv.exists() and not letter.exists()  # both files gone
    reset_settings_cache()


def test_removing_a_candidate_that_does_not_exist_is_a_404(client):
    assert client.delete("/api/candidates/999").status_code == 404
    assert client.post("/api/candidates/bulk-remove", json={"candidate_ids": []}).status_code == 400
