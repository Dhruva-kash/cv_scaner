"""Cover letter classification, position extraction and attachment."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.models.entities import Candidate, SourceDocument
from backend.services.cv_parser.classify import classify_document, extract_position_applied
from backend.services.extraction.cover_letters import match_candidate, read_cover_letter
from backend.services.extraction.pipeline import process_cv_file
from tests.conftest import SAMPLE_CV_TEXT, minimal_extraction

LETTER = """Test Candidate
London, UK | test.candidate@example.com

14 March 2026

Dear Hiring Manager,

Re: Senior Data Engineer

I am writing to apply for the Senior Data Engineer position at Northwind. With eight
years building data platforms in regulated financial services, I believe my background
maps closely to what your team needs.

At Northgate Payments I lead the pipelines that process forty million payment events
a day, and I ran the migration of our warehouse to Snowflake.

Yours sincerely,
Test Candidate
"""


class TestClassification:
    def test_a_letter_is_recognised_by_its_shape(self):
        result = classify_document("document1.pdf", LETTER)
        assert result.document_type == "cover_letter"
        assert result.reasons

    def test_a_cv_is_recognised_by_its_sections(self):
        result = classify_document("document2.pdf", SAMPLE_CV_TEXT)
        assert result.document_type == "cv"

    def test_the_filename_alone_is_enough(self):
        assert classify_document("jane_cover_letter.pdf", "").document_type == "cover_letter"

    def test_a_cv_mentioning_dear_is_still_a_cv(self):
        # "Dear" can appear in a quoted reference or testimonial on a CV.
        text = SAMPLE_CV_TEXT + '\n\nReference: "Dear colleagues, Jane was excellent." - A Manager\n'
        assert classify_document("jane_resume.pdf", text).document_type == "cv"

    @pytest.mark.parametrize(
        "name", ["aisha_rahman_cv.pdf", "priya_venkatesan_cv.docx", "chen_wei_cv.txt"]
    )
    def test_real_sample_cvs_are_not_misread_as_letters(self, sample_cv_dir, name):
        from backend.services.cv_parser.dispatcher import parse_file

        parsed = parse_file(sample_cv_dir / name)
        assert classify_document(name, parsed.text).document_type == "cv"


class TestPositionExtraction:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("Re: Senior Data Engineer\n\nI am writing", "Senior Data Engineer"),
            ("Subject: Application for Product Manager", "Product Manager"),
            ("Position: Cloud Security Engineer", "Cloud Security Engineer"),
            ("Applying for: Lead Backend Engineer", "Lead Backend Engineer"),
            ("I am applying for the post of Sales Director advertised online.", "Sales Director"),
            ("I wish to express my interest in the Data Analyst role.", "Data Analyst"),
            ("I would like to apply for the Machine Learning Engineer position at Helix.",
             "Machine Learning Engineer"),
        ],
    )
    def test_common_phrasings(self, text, expected):
        assert extract_position_applied(text) == expected

    @pytest.mark.parametrize(
        "text", ["Dear Sir, I enclose my CV.", "Ref: JOB-2026-00184", "", "Hello there."]
    )
    def test_no_role_named_returns_none(self, text):
        assert extract_position_applied(text) is None

    def test_a_whole_sentence_is_not_mistaken_for_a_title(self):
        text = "Position: I have been working in data engineering for a very long time indeed now"
        assert extract_position_applied(text) is None

    def test_the_full_letter(self):
        assert extract_position_applied(LETTER) == "Senior Data Engineer"


class TestReadingWithoutTheModel:
    def test_the_position_is_found_even_when_the_model_is_offline(self, monkeypatch):
        from backend.services.llm.base import LLMUnavailableError

        def offline(*args, **kwargs):
            raise LLMUnavailableError("server offline")

        monkeypatch.setattr("backend.services.extraction.cover_letters.structured_call", offline)
        extraction, meta = read_cover_letter(LETTER, "letter.txt")
        assert extraction.position_applied == "Senior Data Engineer"
        assert "model_error" in meta

    def test_the_text_beats_the_model(self, fake_provider, monkeypatch):
        # The model says one thing, the letter's reference line says another.
        payload = {
            "position_applied": "Junior Analyst",
            "company_applied_to": "Northwind",
            "summary": "A summary.",
            "key_points": [],
        }
        monkeypatch.setattr(
            "backend.services.extraction.cover_letters.structured_call",
            lambda *a, **k: type("R", (), {"data": __import__("backend.schemas.jd", fromlist=["x"]).CoverLetterExtraction(**payload), "model": "fake", "duration_ms": 1})(),
        )
        extraction, meta = read_cover_letter(LETTER, "letter.txt")
        assert extraction.position_applied == "Senior Data Engineer"
        assert meta["position_source"] == "text"


@pytest.fixture
def candidate_in_db(db, fake_provider, monkeypatch, tmp_path):
    """One processed candidate to attach a letter to."""
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction",
        lambda extraction, text=None: None,
    )
    cv = tmp_path / "test_candidate_cv.txt"
    cv.write_text(SAMPLE_CV_TEXT, encoding="utf-8")
    fake_provider.responses = [json.dumps(minimal_extraction())]
    process_cv_file(db, cv)
    db.commit()
    return db.query(Candidate).one()


class TestMatching:
    def test_matched_on_email(self, db, candidate_in_db):
        from backend.schemas.jd import CoverLetterExtraction

        found, how = match_candidate(db, LETTER, "letter.txt", CoverLetterExtraction())
        assert found is not None and found.id == candidate_in_db.id
        assert how == "email"

    def test_matched_on_name_when_no_email(self, db, candidate_in_db):
        from backend.schemas.jd import CoverLetterExtraction

        text = LETTER.replace("test.candidate@example.com", "").replace("| ", "")
        found, how = match_candidate(db, text, "letter.txt", CoverLetterExtraction())
        assert found is not None and found.id == candidate_in_db.id
        assert how in {"name", "phone", "filename"}

    def test_an_unknown_person_matches_nobody(self, db, candidate_in_db):
        from backend.schemas.jd import CoverLetterExtraction

        text = LETTER.replace("Test Candidate", "Someone Else").replace(
            "test.candidate@example.com", "someone.else@example.com"
        )
        found, _ = match_candidate(db, text, "unknown.txt", CoverLetterExtraction())
        assert found is None

    def test_a_similar_but_different_name_is_not_attached(self, db, candidate_in_db):
        # Attaching to the wrong person would put a false "applied for" on them.
        from backend.schemas.jd import CoverLetterExtraction

        text = "Dear Hiring Manager,\n\nRe: Analyst\n\nYours sincerely,\nTest Candidature\n"
        found, _ = match_candidate(db, text, "random_letter.txt", CoverLetterExtraction())
        assert found is None


class TestPipelineIntegration:
    def test_a_letter_attaches_rather_than_creating_a_candidate(
        self, db, candidate_in_db, fake_provider, tmp_path
    ):
        letter = tmp_path / "test_candidate_cover_letter.txt"
        letter.write_text(LETTER, encoding="utf-8")

        fake_provider.responses = [
            json.dumps(
                {
                    "position_applied": "Senior Data Engineer",
                    "company_applied_to": "Northwind",
                    "summary": "Eight years in data engineering with Snowflake migration experience.",
                    "key_points": ["Snowflake migration"],
                }
            )
        ]
        outcome = process_cv_file(db, letter)
        db.commit()

        assert outcome.status == "cover_letter"
        assert db.query(Candidate).count() == 1  # no second candidate

        candidate = db.query(Candidate).one()
        assert candidate.position_applied == "Senior Data Engineer"
        assert candidate.cover_letter_document_id is not None
        assert candidate.cover_letter_summary

    def test_a_letter_uploaded_with_a_cv_goes_to_that_candidate(
        self, db, candidate_in_db, fake_provider, tmp_path
    ):
        # A letter naming nobody the database knows: only the upload pairing says whose it is.
        from backend.models.entities import LetterPairing
        from backend.services.cv_parser.dispatcher import file_hash

        letter = tmp_path / "letter.txt"
        letter.write_text(
            "Dear Hiring Manager,\n\nI would like to apply for the advertised role.\n\nKind regards\n",
            encoding="utf-8",
        )
        cv = db.get(SourceDocument, candidate_in_db.source_document_id)
        db.add(LetterPairing(letter_hash=file_hash(letter), cv_hash=cv.file_hash))
        db.commit()

        fake_provider.responses = [json.dumps({"position_applied": "Supply Chain Analyst",
                                               "company_applied_to": "PLM Nordic",
                                               "summary": "Keen on market entry work.", "key_points": []})]
        outcome = process_cv_file(db, letter)
        db.commit()

        assert outcome.status == "cover_letter"
        assert outcome.candidate_code == candidate_in_db.candidate_code
        assert db.query(Candidate).count() == 1
        assert candidate_in_db.cover_letter_document_id is not None

    def test_the_employer_a_letter_names_is_kept_even_without_a_role(
        self, db, candidate_in_db, fake_provider, tmp_path
    ):
        # William's letter named PLM Nordic and no role; the column said "Not stated".
        letter = tmp_path / "test_candidate_cover_letter.txt"
        letter.write_text(
            "Motivation Letter - PLM Nordic\n\nDear Angad,\n\n"
            "I had not heard of PLM before I saw your advertisement, but what you do is "
            "exactly the analytical and commercial work I enjoy.\n\n"
            "Best regards,\nTest Candidate\ntest.candidate@example.com\n",
            encoding="utf-8",
        )
        fake_provider.responses = [json.dumps({"position_applied": None, "company_applied_to": "PLM Nordic",
                                               "summary": None, "key_points": []})]
        process_cv_file(db, letter)
        db.commit()

        candidate = db.query(Candidate).one()
        assert candidate.company_applied_to == "PLM Nordic"
        assert candidate.position_applied is None

    def test_an_attached_letter_is_not_read_again_on_the_next_folder_run(
        self, db, candidate_in_db, fake_provider, tmp_path
    ):
        letter = tmp_path / "test_candidate_cover_letter.txt"
        letter.write_text(LETTER, encoding="utf-8")
        fake_provider.responses = [json.dumps({"position_applied": "Senior Data Engineer", "company_applied_to": None,
                                               "summary": None, "key_points": []})]
        assert process_cv_file(db, letter).status == "cover_letter"
        db.commit()
        calls = len(fake_provider.calls)

        again = process_cv_file(db, letter)
        assert (again.status, again.stage) == ("skipped", "duplicate")
        assert again.candidate_code == candidate_in_db.candidate_code
        assert len(fake_provider.calls) == calls  # the model was not asked again

    def test_the_document_is_stored_as_a_cover_letter(
        self, db, candidate_in_db, fake_provider, tmp_path
    ):
        letter = tmp_path / "cl.txt"
        letter.write_text(LETTER, encoding="utf-8")
        fake_provider.responses = [json.dumps({"position_applied": None, "company_applied_to": None,
                                               "summary": None, "key_points": []})]
        process_cv_file(db, letter)
        db.commit()

        types = {d.document_type for d in db.query(SourceDocument).all()}
        assert types == {"cv", "cover_letter"}

    def test_an_unmatched_letter_is_kept_and_explained(self, db, fake_provider, tmp_path):
        letter = tmp_path / "stranger.txt"
        letter.write_text(
            LETTER.replace("Test Candidate", "Nobody Known").replace(
                "test.candidate@example.com", "nobody@example.com"
            ),
            encoding="utf-8",
        )
        fake_provider.responses = [json.dumps({"position_applied": "Senior Data Engineer",
                                               "company_applied_to": None, "summary": None,
                                               "key_points": []})]
        outcome = process_cv_file(db, letter)
        db.commit()

        assert outcome.status == "cover_letter"
        assert outcome.candidate_id is None
        assert any("no candidate" in w.lower() for w in outcome.warnings)
        # The document is still on file rather than thrown away.
        assert db.query(SourceDocument).filter_by(document_type="cover_letter").count() == 1

    def test_a_letter_does_not_run_the_cv_extraction_prompt(
        self, db, candidate_in_db, fake_provider, tmp_path
    ):
        letter = tmp_path / "cl2.txt"
        letter.write_text(LETTER, encoding="utf-8")
        fake_provider.responses = [json.dumps({"position_applied": "X", "company_applied_to": None,
                                               "summary": None, "key_points": []})]
        fake_provider.calls.clear()
        process_cv_file(db, letter)
        db.commit()

        sent = "\n".join(m.content for call in fake_provider.calls for m in call)
        assert "COVER_LETTER_START" in sent
        assert "CV_DOCUMENT_START" not in sent
class TestPilePairing:
    """CVs and letters dropped in together, in any order, with no pairing given."""

    @pytest.fixture
    def three_candidates(self, db, fake_provider, monkeypatch, tmp_path):
        """Three processed candidates with CV files named cv1..cv3."""
        monkeypatch.setattr(
            "backend.services.extraction.pipeline.generate_summary_from_extraction",
            lambda extraction, text=None: None,
        )
        people = [
            ("cv1.txt", "Ingrid Solvang", "ingrid@example.com", "Bergen", "Fjordkraft"),
            ("cv2.txt", "Petter Lindahl", "petter@example.com", "Trondheim", "Kongsberg Maritime"),
            ("cv3.txt", "Amira Haddad", "amira@example.com", "Stavanger", "Aibel"),
        ]
        made = {}
        for filename, name, email, town, employer in people:
            cv = tmp_path / filename
            cv.write_text(
                f"{name}\nSupply Chain Analyst\n{email} | {town}, Norway\n\n"
                f"EXPERIENCE\nSupply Chain Analyst, {employer} ({town}) 2021 - Present\n"
                f"- Planned shipments for the {employer} yard in {town}\n\n"
                f"EDUCATION\nMSc Logistics, {town} School of Economics, 2021\n\n"
                f"SKILLS\nExcel, Power BI\n",
                encoding="utf-8",
            )
            fake_provider.responses = [json.dumps(minimal_extraction(candidate={
                "name": name, "email": email, "phone": None, "location": f"{town}, Norway",
                "linkedin": None, "portfolio": None, "website": None,
            }))]
            process_cv_file(db, cv)
            db.commit()
            made[name] = (cv, db.query(Candidate).filter_by(email=email).one())
        return made

    def _letter(self, tmp_path, filename, body):
        path = tmp_path / filename
        path.write_text(body, encoding="utf-8")
        return path

    def test_the_matching_cv_filename_pairs_a_letter_that_names_nobody(
        self, db, three_candidates, tmp_path
    ):
        from backend.schemas.jd import CoverLetterExtraction

        letter = (
            "Dear Hiring Manager,\n\nI would like to apply for the advertised position. "
            "I enjoy planning and would be glad to discuss my application.\n\nKind regards\n"
        )
        found, how = match_candidate(db, letter, "cl2.txt", CoverLetterExtraction())
        assert found is three_candidates["Petter Lindahl"][1]
        assert how == "the CV file's name"

    def test_wording_shared_with_one_cv_pairs_the_letter(self, db, three_candidates, tmp_path):
        from backend.schemas.jd import CoverLetterExtraction

        # No name, no email, no useful filename: only the letter's own content
        # ties it to Amira's CV.
        letter = (
            "Dear Hiring Manager,\n\nI am writing to apply for the Logistics Coordinator role. "
            "Since 2021 I have planned yard shipments at Aibel in Stavanger, after my MSc at "
            "Stavanger School of Economics.\n\nYours sincerely\n"
        )
        found, how = match_candidate(db, letter, "document_7.txt", CoverLetterExtraction())
        assert found is three_candidates["Amira Haddad"][1]
        assert how == "wording shared with the CV"

    def test_a_letter_matching_nobody_in_particular_is_left_alone(self, db, three_candidates):
        from backend.schemas.jd import CoverLetterExtraction

        # Same profession, same country, but none of the three CVs in particular.
        letter = (
            "Dear Hiring Manager,\n\nI am a supply chain analyst in Norway looking for a new "
            "position in planning and logistics.\n\nYours sincerely\n"
        )
        found, _ = match_candidate(db, letter, "letter.txt", CoverLetterExtraction())
        assert found is None

    def test_nothing_is_decided_from_a_single_cv(self, db, candidate_in_db):
        """One CV gives no idea which words are distinctive, so content is ignored."""
        from backend.services.extraction.cover_letters import match_on_content

        text = LETTER.replace("Test Candidate", "Someone Else").replace(
            "test.candidate@example.com", "someone.else@example.com"
        )
        assert match_on_content(db, text) is None

    @pytest.mark.parametrize("letter,cv", [
        ("cl1.pdf", "cv1.pdf"),
        ("CL_3.pdf", "CV_3.pdf"),
        ("John_CoverLetter_PLM.pdf", "John_Resume_PLM.pdf"),
        ("soknad-marte.docx", "cv-marte.docx"),
        ("Motivasjon Nils Berg.pdf", "CV Nils Berg.pdf"),
    ])
    def test_the_two_files_of_one_application_reduce_to_the_same_key(self, letter, cv):
        from backend.services.extraction.cover_letters import _file_key

        assert _file_key(letter) == _file_key(cv) != ""

    def test_a_different_persons_files_do_not(self):
        from backend.services.extraction.cover_letters import _file_key

        assert _file_key("cl1.pdf") != _file_key("cv2.pdf")
        assert _file_key("CV Nils Berg.pdf") != _file_key("CV Marte Lie.pdf")

    def test_cvs_are_read_before_letters_whatever_the_order(self):
        from backend.services.batch.runner import cvs_first

        pile = [
            "cv1.pdf", "cv2.pdf", "cv3.pdf", "cl1.pdf", "cl2.pdf",
            "cl4.pdf", "cv4.pdf", "cl3.pdf",
        ]
        order = [p.name for p in cvs_first(pile)]
        assert order[:4] == ["cv1.pdf", "cv2.pdf", "cv3.pdf", "cv4.pdf"]
        assert sorted(order[4:]) == ["cl1.pdf", "cl2.pdf", "cl3.pdf", "cl4.pdf"]

    def test_a_letter_read_before_its_cv_is_attached_once_the_cv_arrives(
        self, db, fake_provider, monkeypatch, tmp_path
    ):
        from backend.services.extraction.cover_letters import attach_pending_letters

        monkeypatch.setattr(
            "backend.services.extraction.pipeline.generate_summary_from_extraction",
            lambda extraction, text=None: None,
        )
        letter = tmp_path / "cl9.txt"
        letter.write_text(
            "Dear Hiring Manager,\n\nI am writing to apply for the advertised role.\n\n"
            "Yours sincerely,\nTest Candidate\n",
            encoding="utf-8",
        )
        fake_provider.responses = [json.dumps({"position_applied": "Analyst", "company_applied_to": None,
                                               "summary": None, "key_points": []})]
        first = process_cv_file(db, letter)
        db.commit()
        assert (first.status, first.candidate_id) == ("cover_letter", None)

        cv = tmp_path / "cv9.txt"
        cv.write_text(SAMPLE_CV_TEXT, encoding="utf-8")
        fake_provider.responses = [json.dumps(minimal_extraction())]
        process_cv_file(db, cv)
        db.commit()

        attached = attach_pending_letters(db)
        db.commit()
        assert [a["filename"] for a in attached] == ["cl9.txt"]
        candidate = db.query(Candidate).one()
        assert candidate.cover_letter_document_id is not None
        assert candidate.position_applied == "Analyst"
