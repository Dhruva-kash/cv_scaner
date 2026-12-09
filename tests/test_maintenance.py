"""The repairs a stored database gets on startup, and when it stops getting them.

Every launch used to re-derive relevant experience, re-read the skills out of
every stored CV and re-file every skill, over the whole database, before the
page would load. The work is idempotent, so the second run and the two hundredth
produce exactly what the first did - at a cost that grows with the number of
candidates and is paid again every time the program opens.

It now records what the rules were when it last ran and skips the passes while
they are unchanged, which is almost always. These tests hold both halves: that
an upgrade still gets its repair, and that an unchanged database is left alone.
"""
from __future__ import annotations

import json

import pytest

from backend.models.entities import AppState, Candidate
from backend.services import maintenance
from backend.services.extraction.pipeline import process_cv_file
from tests.conftest import SAMPLE_CV_TEXT, minimal_extraction


@pytest.fixture
def one_candidate(db, tmp_path, fake_provider, monkeypatch):
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction",
        lambda extraction, text=None: None,
    )
    path = tmp_path / "cv.txt"
    path.write_text(SAMPLE_CV_TEXT, encoding="utf-8")
    fake_provider.responses = [json.dumps(minimal_extraction())]
    process_cv_file(db, path)
    db.commit()
    return db


class TestTheVersionItRecords:
    def test_a_fresh_database_remembers_nothing(self, db):
        assert maintenance.recorded_version(db) is None

    def test_running_the_passes_records_the_version(self, db):
        outcome = maintenance.run_startup_maintenance(db)
        assert outcome["ran"] is True
        assert maintenance.recorded_version(db) == maintenance.current_version()

    def test_the_version_follows_the_rules_that_matter(self, monkeypatch):
        """Adding a skill to the canonical table is a rule change in itself."""
        before = maintenance.current_version()
        from backend.services.normalization import skills

        monkeypatch.setitem(skills.CANONICAL_SKILLS, "Fictional Tool Xyz", ("tools", ()))
        assert maintenance.current_version() != before

    def test_a_scoring_change_is_a_rule_change_too(self, monkeypatch):
        before = maintenance.current_version()
        from backend.services.ats import scoring

        monkeypatch.setattr(scoring, "ENGINE_VERSION", "99.0")
        assert maintenance.current_version() != before


class TestWhenItRuns:
    def test_the_first_launch_on_a_database_runs_them(self, one_candidate):
        assert maintenance.run_startup_maintenance(one_candidate)["ran"] is True

    def test_the_next_launch_does_not(self, one_candidate):
        maintenance.run_startup_maintenance(one_candidate)
        one_candidate.commit()

        second = maintenance.run_startup_maintenance(one_candidate)
        assert second["ran"] is False
        assert second["reason"] == "already current"

    def test_an_upgrade_runs_them_again(self, one_candidate, monkeypatch):
        maintenance.run_startup_maintenance(one_candidate)
        one_candidate.commit()

        monkeypatch.setattr(maintenance, "RULES_VERSION", maintenance.RULES_VERSION + 1)
        assert maintenance.run_startup_maintenance(one_candidate)["ran"] is True
        assert maintenance.recorded_version(one_candidate) == maintenance.current_version()

    def test_a_skipped_run_touches_no_candidate(self, one_candidate, monkeypatch):
        """Not merely 'changes nothing': it must not do the work at all."""
        maintenance.run_startup_maintenance(one_candidate)
        one_candidate.commit()

        from backend.services.extraction import persistence

        def refuse(*args, **kwargs):
            raise AssertionError("a pass ran on an unchanged database")

        monkeypatch.setattr(persistence, "refresh_relevant_experience", refuse)
        monkeypatch.setattr(persistence, "rederive_skills", refuse)
        monkeypatch.setattr(persistence, "refresh_skill_categories", refuse)

        assert maintenance.run_startup_maintenance(one_candidate)["ran"] is False

    def test_a_pass_that_fails_is_not_recorded_as_done(self, one_candidate):
        """Otherwise one bad launch would skip the repair for good."""
        from backend.services.extraction import persistence

        def explode(*args, **kwargs):
            raise RuntimeError("the database went away")

        monkeypatched = persistence.rederive_skills
        try:
            persistence.rederive_skills = explode
            with pytest.raises(RuntimeError):
                maintenance.run_startup_maintenance(one_candidate)
        finally:
            persistence.rederive_skills = monkeypatched

        one_candidate.rollback()
        assert maintenance.recorded_version(one_candidate) is None

    def test_force_runs_them_whatever_is_recorded(self, one_candidate):
        maintenance.run_startup_maintenance(one_candidate)
        one_candidate.commit()
        assert maintenance.run_startup_maintenance(one_candidate, force=True)["ran"] is True


class TestWhatItStillRepairs:
    def test_an_old_database_still_gets_its_skills_read_again(self, one_candidate):
        """The reason the passes exist, with the version marker out of the way.

        A profile stored before the prose sweep existed keeps whatever skills
        the model listed. The pass reads the stored CV text again and adds what
        the newer rule finds, without the model and without the file.
        """
        candidate = one_candidate.query(Candidate).one()
        for skill in list(candidate.skills):
            one_candidate.delete(skill)
        one_candidate.commit()
        one_candidate.expire_all()
        assert one_candidate.query(Candidate).one().skills == []

        outcome = maintenance.run_startup_maintenance(one_candidate, force=True)
        one_candidate.commit()
        one_candidate.expire_all()

        assert outcome["profiles_changed"] == 1
        assert one_candidate.query(Candidate).one().skills, "no skills came back"

    def test_the_marker_lives_in_the_database_it_describes(self, db):
        maintenance.run_startup_maintenance(db)
        db.commit()
        row = db.get(AppState, maintenance.STATE_KEY)
        assert row is not None and row.value == maintenance.current_version()
