"""The batch runner under concurrency, cancellation and a model server that goes away."""
from __future__ import annotations

import json
import time

import pytest

from backend.core.config import reset_settings_cache
from backend.database.session import session_scope
from backend.models.entities import ProcessingJob, ProcessingLog, SourceDocument
from backend.services.batch import runner
from backend.services.llm.base import LLMUnavailableError
from tests.conftest import SAMPLE_CV_TEXT, minimal_extraction


@pytest.fixture
def folder(tmp_path):
    """Twelve distinct CV files."""
    directory = tmp_path / "incoming"
    directory.mkdir()
    for index in range(12):
        (directory / f"cv_{index:02d}.txt").write_text(f"{SAMPLE_CV_TEXT}\nReference {index}\n", encoding="utf-8")
    return directory


@pytest.fixture
def settings(temp_db, monkeypatch):
    def apply(**values):
        for key, value in values.items():
            monkeypatch.setenv(key, str(value))
        reset_settings_cache()

    monkeypatch.setattr("backend.services.extraction.pipeline.generate_summary_from_extraction", lambda e, t=None: None)
    yield apply
    # A job thread still running after teardown would open a fresh connection
    # with whatever database path is configured by then.
    deadline = time.time() + 30
    while runner._active_jobs and time.time() < deadline:
        time.sleep(0.05)
    assert not runner._active_jobs, "a batch job outlived its test"


def _wait(job_id: int) -> dict:
    deadline = time.time() + 60
    while time.time() < deadline:
        status = runner.job_status(job_id, include_entries=True)
        if status["status"] in ("completed", "cancelled"):
            return status
        time.sleep(0.1)
    raise AssertionError("the job did not finish")


def test_counters_are_exact_with_several_workers(settings, fake_provider, folder):
    # Read-modify-write counters used to lose increments when workers finished together.
    settings(PROCESSING_CONCURRENCY=4)
    fake_provider.install(json.dumps(minimal_extraction()))
    status = _wait(runner.start_job(str(folder))["job_id"])
    assert status["processed"] == status["total"] == 12
    assert status["successful"] + status["failed"] + status["skipped"] == 12


def test_a_cover_letter_is_read_after_the_cv_and_attached(settings, fake_provider, tmp_path):
    """"Cover Letter William.pdf" sorts before "CV William.pdf", so it used to be
    read while its candidate did not exist yet, and stayed unattached."""
    from backend.models.entities import Candidate

    directory = tmp_path / "william"
    directory.mkdir()
    (directory / "CV william.txt").write_text(SAMPLE_CV_TEXT, encoding="utf-8")
    (directory / "Cover Letter william.txt").write_text(
        "Dear Hiring Manager,\n\nI am applying for the role of Supply Chain Analyst.\n"
        "test.candidate@example.com\n\nYours sincerely,\nTest Candidate\n",
        encoding="utf-8",
    )
    settings(PROCESSING_CONCURRENCY=1)
    fake_provider.install(
        json.dumps(minimal_extraction()),
        json.dumps({"position_applied": "Supply Chain Analyst", "company_applied_to": None,
                    "summary": None, "key_points": []}),
    )

    status = _wait(runner.start_job(str(directory))["job_id"])
    assert [entry["filename"] for entry in status["entries"]] == ["CV william.txt", "Cover Letter william.txt"]

    with session_scope() as session:
        candidate = session.query(Candidate).one()
        assert candidate.cover_letter_document_id is not None
        assert candidate.position_applied == "Supply Chain Analyst"


def test_a_letter_left_over_from_an_earlier_run_is_attached_without_the_model(
    settings, fake_provider, tmp_path
):
    from backend.models.entities import Candidate
    from backend.services.extraction.cover_letters import attach_pending_letters
    from backend.services.extraction.pipeline import process_cv_file

    letter = tmp_path / "Cover Letter william.txt"
    letter.write_text("Dear Hiring Manager,\n\nI am applying for the role of Supply Chain Analyst.\n"
                      "test.candidate@example.com\n\nYours sincerely,\nTest Candidate\n", encoding="utf-8")
    cv = tmp_path / "CV william.txt"
    cv.write_text(SAMPLE_CV_TEXT, encoding="utf-8")
    settings()

    with session_scope() as session:
        fake_provider.install(json.dumps({"position_applied": "Supply Chain Analyst", "company_applied_to": None,
                                          "summary": "Keen on supply chain.", "key_points": []}))
        assert process_cv_file(session, letter).status == "cover_letter"  # nobody to attach to yet
        fake_provider.install(json.dumps(minimal_extraction()))
        process_cv_file(session, cv)

    calls = len(fake_provider.calls)
    with session_scope() as session:
        attached = attach_pending_letters(session)
        assert [a["filename"] for a in attached] == ["Cover Letter william.txt"]
        candidate = session.query(Candidate).one()
        assert candidate.cover_letter_document_id is not None
        assert candidate.position_applied == "Supply Chain Analyst"
        assert candidate.cover_letter_summary == "Keen on supply chain."
    assert len(fake_provider.calls) == calls  # the letter was not read again

    with session_scope() as session:  # nothing left to do on a second pass
        assert attach_pending_letters(session) == []


def test_uploading_a_cv_with_its_cover_letter_links_the_two(settings, fake_provider, tmp_path):
    """The recruiter says which letter belongs to which CV, so no matching is needed."""
    from fastapi.testclient import TestClient

    from backend.main import app
    from backend.models.entities import Candidate

    settings(CV_DIRECTORY=str(tmp_path / "store"), PROCESSING_CONCURRENCY=1)
    fake_provider.install(
        json.dumps(minimal_extraction()),
        json.dumps({"position_applied": None, "company_applied_to": "PLM Nordic",
                    "summary": "Keen on market entry work.", "key_points": []}),
    )
    client = TestClient(app)
    response = client.post(
        "/api/processing/upload-pair",
        files={
            "cv": ("CV william.txt", SAMPLE_CV_TEXT.encode(), "text/plain"),
            # No name or email the database could match on.
            "cover_letter": ("Motivation letter.txt",
                             b"Dear Angad,\n\nI saw your advertisement and would like to apply.\n\nRegards\n",
                             "text/plain"),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cv"] == "CV william.txt" and body["cover_letter"] == "Motivation letter.txt"

    status = _wait(body["job_id"])
    assert [e["filename"] for e in status["entries"]] == ["CV william.txt", "Motivation letter.txt"]
    with session_scope() as session:
        candidate = session.query(Candidate).one()
        assert candidate.cover_letter_document_id is not None
        assert candidate.company_applied_to == "PLM Nordic"
        assert candidate.cover_letter_summary == "Keen on market entry work."


def test_a_pile_of_cvs_and_letters_is_read_in_one_run_and_paired(settings, fake_provider, tmp_path):
    """The whole point of the upload box: any mixture, any order, no pairing given."""
    from fastapi.testclient import TestClient

    from backend.main import app
    from backend.models.entities import Candidate

    settings(CV_DIRECTORY=str(tmp_path / "store"), PROCESSING_CONCURRENCY=1)

    def cv_text(name, email, town, employer):
        return (
            f"{name}\nSupply Chain Analyst\n{email} | {town}, Norway\n\n"
            f"EXPERIENCE\nSupply Chain Analyst, {employer} ({town}) 2021 - Present\n"
            f"- Planned shipments for the {employer} yard in {town}\n\n"
            f"EDUCATION\nMSc Logistics, {town} School of Economics, 2021\n\n"
            f"SKILLS\nExcel, Power BI\n"
        )

    def letter_text(role):
        return (
            f"Dear Hiring Manager,\n\nI am writing to apply for the {role} position. "
            "I would be glad to discuss my application.\n\nYours sincerely\n"
        )

    people = [
        ("Ingrid Solvang", "ingrid@example.com", "Bergen", "Fjordkraft"),
        ("Petter Lindahl", "petter@example.com", "Trondheim", "Kongsberg Maritime"),
    ]
    # Two CVs and two letters, and nothing in a letter but its filename ties it
    # to a person: cl2 belongs to cv2.
    fake_provider.install(
        *[json.dumps(minimal_extraction(candidate={
            "name": name, "email": email, "phone": None, "location": f"{town}, Norway",
            "linkedin": None, "portfolio": None, "website": None,
        })) for name, email, town, _ in people],
        *[json.dumps({"position_applied": role, "company_applied_to": "PLM Nordic",
                      "summary": None, "key_points": []})
          for role in ("Logistics Coordinator", "Planner")],
    )

    client = TestClient(app)
    response = client.post(
        "/api/processing/upload",
        files=[
            # Deliberately out of order, letters before their CVs.
            ("files", ("cl2.txt", letter_text("Planner").encode(), "text/plain")),
            ("files", ("cv1.txt", cv_text(*people[0]).encode(), "text/plain")),
            ("files", ("cl1.txt", letter_text("Logistics Coordinator").encode(), "text/plain")),
            ("files", ("cv2.txt", cv_text(*people[1]).encode(), "text/plain")),
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["saved_count"] == 4 and body["job_id"]

    status = _wait(body["job_id"])
    # The CVs were read first, so each letter had somebody to attach to.
    assert [e["filename"] for e in status["entries"]][:2] == ["cv1.txt", "cv2.txt"]
    assert status["successful"] + status["skipped"] >= 2

    with session_scope() as session:
        letters = {
            c.name: session.get(SourceDocument, c.cover_letter_document_id).filename
            for c in session.query(Candidate).all()
            if c.cover_letter_document_id
        }
    assert letters == {"Ingrid Solvang": "cl1.txt", "Petter Lindahl": "cl2.txt"}


def test_a_run_left_open_by_a_restart_is_closed_and_its_files_handed_back(settings):
    """The row said "running" forever, with a file stuck on "processing"."""
    settings()
    with session_scope() as session:
        job = ProcessingJob(directory="(upload)", status="running", total_files=3, model="test")
        session.add(job)
        session.flush()
        session.add(ProcessingLog(job_id=job.id, filename="cv1.pdf", file_path="C:/cvs/cv1.pdf",
                                  status="success", model="test"))
        session.add(ProcessingLog(job_id=job.id, filename="cv2.pdf", file_path="C:/cvs/cv2.pdf",
                                  status="processing", model="test"))
        session.add(ProcessingLog(job_id=job.id, filename="cl1.pdf", file_path="C:/cvs/cl1.pdf",
                                  status="pending", model="test"))
        job_id = job.id

    # The files it never finished come back, so the next start can read them.
    assert runner.release_orphaned_jobs() == ["C:/cvs/cv2.pdf", "C:/cvs/cl1.pdf"]

    status = runner.job_status(job_id, include_entries=True)
    assert status["status"] == "cancelled"
    assert "closed" in status["error"]
    by_name = {e["filename"]: e["status"] for e in status["entries"]}
    assert by_name == {"cv1.pdf": "success", "cv2.pdf": "cancelled", "cl1.pdf": "cancelled"}
    assert runner._pending_entries(job_id) == []
    assert runner.release_orphaned_jobs() == []  # nothing left to close


def test_starting_up_carries_on_where_the_last_run_stopped(settings, fake_provider, tmp_path):
    """Closing the window by accident should cost the CV in flight, nothing more."""
    from fastapi.testclient import TestClient

    from backend.main import app
    from backend.models.entities import Candidate

    settings(CV_DIRECTORY=str(tmp_path / "store"), PROCESSING_CONCURRENCY=1)
    cv = tmp_path / "left_over_cv.txt"
    cv.write_text(SAMPLE_CV_TEXT, encoding="utf-8")

    with session_scope() as session:
        job = ProcessingJob(directory="(upload)", status="running", total_files=1, model="test")
        session.add(job)
        session.flush()
        session.add(ProcessingLog(job_id=job.id, filename=cv.name, file_path=str(cv),
                                  status="processing", model="test"))

    fake_provider.install(json.dumps(minimal_extraction()))
    # Starting the application is what picks the file up again.
    with TestClient(app):
        deadline = time.time() + 60
        while runner.running_job_ids() and time.time() < deadline:
            time.sleep(0.05)

    with session_scope() as session:
        assert session.query(Candidate).count() == 1


class TestStoppingOnPurpose:
    """The application runs in the background, so stopping it is a deliberate act."""

    def _client(self, monkeypatch):
        from fastapi.testclient import TestClient

        from backend.api import routes_system
        from backend.main import app

        stopped = []
        monkeypatch.setattr(routes_system, "_stop_soon", lambda *a, **k: stopped.append(True))
        return TestClient(app), stopped

    def test_stopping_ends_the_process(self, settings, monkeypatch):
        settings()
        client, stopped = self._client(monkeypatch)
        response = client.post("/api/system/shutdown", json={"confirm": True})
        assert response.status_code == 200
        assert "stopping" in response.json()["message"].lower()
        assert stopped == [True]

    def test_a_run_in_progress_has_to_be_confirmed(self, settings, monkeypatch):
        settings()
        client, stopped = self._client(monkeypatch)
        monkeypatch.setattr(runner, "running_job_ids", lambda: [7])

        refused = client.post("/api/system/shutdown", json={"confirm": True})
        assert refused.status_code == 409
        assert "being read" in refused.json()["detail"]
        assert stopped == []

        cancelled = []
        monkeypatch.setattr(runner, "cancel_job", lambda job_id: cancelled.append(job_id) or True)
        forced = client.post("/api/system/shutdown", json={"confirm": True, "force": True})
        assert forced.status_code == 200
        assert cancelled == [7]  # the CV in progress goes back in the queue first
        assert stopped == [True]

    def test_nothing_stops_without_the_confirmation(self, settings, monkeypatch):
        settings()
        client, stopped = self._client(monkeypatch)
        assert client.post("/api/system/shutdown", json={"confirm": False}).status_code == 400
        assert client.post("/api/system/shutdown", json={}).status_code == 422
        assert stopped == []


def test_files_added_while_a_run_is_going_join_that_run(settings, fake_provider, tmp_path, monkeypatch):
    """A second upload used to start a rival job: both fought over the model and
    the page showed only the newer one, so the first looked abandoned."""
    import threading

    settings(PROCESSING_CONCURRENCY=1)
    fake_provider.install(json.dumps(minimal_extraction()))

    started, gate, original = [], threading.Event(), runner._process_one

    def hold_the_first(job_id, log_id, path, force, cancel=None):
        started.append(path.name)
        if len(started) == 1:
            gate.wait(30)  # still busy when the second upload arrives
        return original(job_id, log_id, path, force, cancel)

    monkeypatch.setattr(runner, "_process_one", hold_the_first)

    def files(*names):
        out = []
        for name in names:
            path = tmp_path / name
            path.write_text(f"{SAMPLE_CV_TEXT}\nReference {name}\n", encoding="utf-8")
            out.append(str(path))
        return out

    first = runner.start_files(files("a.txt", "b.txt"), label="(upload)")
    assert first["joined"] is False
    deadline = time.time() + 20
    while not started and time.time() < deadline:
        time.sleep(0.05)

    second = runner.start_files(files("c.txt", "d.txt"), label="(upload)")
    assert second["job_id"] == first["job_id"]
    assert second["joined"] is True and second["total"] == 4

    gate.set()
    status = _wait(first["job_id"])
    assert status["total"] == 4 and status["processed"] == 4
    assert sorted(e["filename"] for e in status["entries"]) == ["a.txt", "b.txt", "c.txt", "d.txt"]
    with session_scope() as session:
        assert session.query(ProcessingJob).count() == 1  # one run, not two


def test_cancelling_cuts_short_the_call_in_progress(temp_db, monkeypatch):
    """Cancel used to only stop the next file: the CV already with the model
    ran on for minutes."""
    import threading

    from backend.services.llm import factory

    stopped = []
    monkeypatch.setattr(factory, "abort_in_flight", lambda: stopped.append(True) or "fake")

    job_id = runner.create_job("x", [], "m")
    event = threading.Event()
    runner._active_jobs[job_id] = event
    try:
        assert runner.cancel_job(job_id) is True
        assert event.is_set()          # no further file starts
        assert stopped == [True]       # and the call already running is ended
    finally:
        runner._active_jobs.pop(job_id, None)

    assert runner.cancel_job(999999) is False


def test_a_file_stopped_part_way_waits_for_retry_instead_of_failing(temp_db, tmp_path, monkeypatch):
    import threading

    from backend.services.extraction.pipeline import ExtractionError

    cv = tmp_path / "cv.txt"
    cv.write_text(SAMPLE_CV_TEXT, encoding="utf-8")
    job_id = runner.create_job("x", [cv], "m")
    with session_scope() as session:
        log_id = session.query(ProcessingLog).filter_by(job_id=job_id).one().id

    cancel = threading.Event()
    cancel.set()  # as cancel_job leaves it, with the connection already closed

    def interrupted(*args, **kwargs):
        raise ExtractionError("The connection to Ollama broke mid-request.", stage="llm")

    monkeypatch.setattr(runner, "process_cv_file", interrupted)
    assert runner._process_one(job_id, log_id, cv, False, cancel) == "cancelled"

    with session_scope() as session:
        entry = session.get(ProcessingLog, log_id)
        assert (entry.status, entry.stage) == ("cancelled", "cancelled")
        assert "Retry" in entry.error
        job = session.get(ProcessingJob, job_id)
        assert (job.failed, job.processed) == (0, 0)  # stopping is not a failure


def test_a_stored_cover_letter_counts_as_a_success(temp_db):
    job_id = runner.create_job("x", [], "m")
    runner._bump(job_id, "cover_letter")
    with session_scope() as session:
        job = session.get(ProcessingJob, job_id)
        assert (job.processed, job.successful, job.failed) == (1, 1, 0)


def test_a_cancelled_job_can_be_resumed(settings, folder, monkeypatch):
    settings(PROCESSING_CONCURRENCY=1)
    job_id = runner.create_job(str(folder), sorted(folder.glob("*.txt")), "m")
    cancel_after_first = iter([False])

    def slow_success(job, log_id, path, force, cancel=None):
        with session_scope() as session:
            entry = session.get(ProcessingLog, log_id)
            entry.status = "success"
        runner._bump(job, "success")
        if next(cancel_after_first, True) is False:
            runner.cancel_job(job)
        return "success"

    monkeypatch.setattr(runner, "_process_one", slow_success)
    status = runner.run_job(job_id)
    assert status["status"] == "cancelled"
    entries = runner.job_status(job_id, include_entries=True)["entries"]
    assert {e["status"] for e in entries} == {"success", "cancelled"}  # none left "pending" forever

    resumed = runner.retry_failed(job_id)
    assert resumed["retried"] == sum(1 for e in entries if e["status"] == "cancelled")
    final = _wait(job_id)
    assert final["processed"] == 12


def test_the_batch_pauses_when_the_model_server_goes_away(settings, fake_provider, folder, monkeypatch):
    settings(PROCESSING_CONCURRENCY=1, PROCESSING_RETRY_COUNT=0)
    fake_provider.install(json.dumps(minimal_extraction()))
    server = {"up": False}
    answer = fake_provider.generate_structured

    def flaky(*args, **kwargs):
        if not server["up"]:
            raise LLMUnavailableError("Cannot reach Ollama at http://localhost:11434.")
        return answer(*args, **kwargs)

    monkeypatch.setattr(fake_provider, "generate_structured", flaky)
    status = _wait(runner.start_job(str(folder))["job_id"])
    assert status["status"] == "cancelled"
    assert status["failed"] == runner.UNREACHABLE_PAUSE_AFTER
    assert "stopped responding" in status["error"]
    assert sum(1 for e in status["entries"] if e["status"] == "cancelled") == 12 - runner.UNREACHABLE_PAUSE_AFTER

    # Once the server is back, Retry processes everything that was left.
    server["up"] = True
    runner.retry_failed(status["job_id"])
    final = _wait(status["job_id"])
    assert final["processed"] == 12 and final["failed"] == 0 and final["error"] is None


def test_a_file_that_can_never_succeed_does_not_loop_for_ever(settings, tmp_path, monkeypatch):
    """A failed file is finished, not waiting.

    The main loop re-reads the queue after every round so that files added to a
    job already running are picked up. While a failed entry still counted as
    waiting, a file that could never succeed came back round every time: the
    job never ended and the pile never moved. Now that the sleep hold is held
    for the length of a job, such a job would have kept the machine awake for
    ever too.
    """
    settings(PROCESSING_CONCURRENCY=1)
    directory = tmp_path / "one"
    directory.mkdir()
    broken = directory / "corrupt.txt"
    broken.write_text("not a CV at all", encoding="utf-8")
    job_id = runner.create_job(str(directory), [broken], "m")

    attempts = {"n": 0}

    def always_fails(job, log_id, path, force, cancel=None):
        attempts["n"] += 1
        with session_scope() as session:
            entry = session.get(ProcessingLog, log_id)
            entry.status = "failed"
            entry.stage = "parse"
            entry.error = "the file is corrupt"
        runner._bump(job, "failed")
        # A regression would spin here for ever. Stop the job rather than hang
        # the suite; the assertion below is what reports it.
        if attempts["n"] > 2:
            runner.cancel_job(job)
        return "failed"

    monkeypatch.setattr(runner, "_process_one", always_fails)
    summary = runner.run_job(job_id)

    assert attempts["n"] == 1, f"the failed file was handed back {attempts['n']} times"
    assert summary["status"] == "completed"
    assert summary["failed"] == 1
