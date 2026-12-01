"""Duplicate detection, search/filtering, job matching and Excel export tests."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from backend.models.entities import Candidate, CandidateScore, JobDescription
from backend.schemas.jd import JDExtraction, SearchFilters
from backend.services.duplicate_detection.detector import (
    detect_duplicates,
    duplicate_summary,
    list_duplicates,
    review_duplicate,
)
from backend.services.excel.export_service import export_candidates
from backend.services.extraction.pipeline import process_cv_file
from backend.services.matching.candidate_service import (
    compare_candidates,
    update_candidate,
)
from backend.services.matching.search import (
    keywords_from_query,
    natural_language_filters,
    search_candidates,
)
from backend.services.matching.service import save_job_description, score_all_candidates
from tests.conftest import minimal_extraction


def make_cv(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


CV_TEMPLATE = """{name}
{title}
{email} | {phone} | {location}

{title}, {company} (March 2019 - Present)
- Built {skills_line}

Previous Role, {previous_company} (Jan 2016 - February 2019)

Education: {degree}, {institution}, {year}

Skills: {skills_line}
Industries: {industry}
"""


@pytest.fixture
def seeded(db, fake_provider, monkeypatch, tmp_path):
    """Three distinct candidates plus one duplicate, all model-faked."""
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction",
        lambda extraction, text=None: None,
    )

    people = [
        dict(name="Ada Lovelace", title="Senior Data Engineer", email="ada@example.com",
             phone="+44 7700 900001", location="London, UK", company="Northgate Payments",
             previous_company="Kestrel Analytics", degree="MSc Data Science",
             institution="University of Edinburgh", year="2016", industry="Fintech",
             skills=["Python", "SQL", "AWS", "Snowflake", "Airflow"]),
        dict(name="Grace Hopper", title="Lead Backend Engineer", email="grace@example.com",
             phone="+44 7700 900002", location="Manchester, UK", company="Vantage Logistics",
             previous_company="Brightpath Retail", degree="BEng Software Engineering",
             institution="University of Manchester", year="2014", industry="Logistics",
             skills=["Go", "Python", "Kubernetes", "PostgreSQL"]),
        dict(name="Alan Turing", title="Junior Developer", email="alan@example.com",
             phone="+44 7700 900003", location="Cambridge, UK", company="Tessera Digital",
             previous_company="Lumen SaaS", degree="BSc Computer Science",
             institution="University of Cambridge", year="2021", industry="SaaS",
             skills=["JavaScript", "React"]),
    ]

    for index, person in enumerate(people, start=1):
        skills_line = ", ".join(person["skills"])
        body = CV_TEMPLATE.format(skills_line=skills_line, **person)
        path = make_cv(tmp_path, f"cv_{index}.txt", body)

        payload = minimal_extraction()
        payload["candidate"].update(
            name=person["name"], email=person["email"], phone=person["phone"],
            location=person["location"],
        )
        payload["professional"].update(
            current_job_title=person["title"], current_company=person["company"],
            industries=[person["industry"]], total_experience_years=None,
        )
        payload["experience"] = [
            {"company": person["company"], "job_title": person["title"],
             "start_date": "March 2019", "end_date": None, "is_current": True,
             "location": person["location"], "industry": person["industry"],
             "responsibilities": [], "achievements": [], "evidence": None},
            {"company": person["previous_company"], "job_title": "Previous Role",
             "start_date": "Jan 2016", "end_date": "February 2019", "is_current": False,
             "location": None, "industry": None, "responsibilities": [],
             "achievements": [], "evidence": None},
        ]
        payload["education"] = [
            {"degree": person["degree"], "specialization": None,
             "institution": person["institution"], "location": None, "start_year": None,
             "graduation_year": int(person["year"]), "grade": None, "evidence": None}
        ]
        payload["skills"] = {
            "technical": person["skills"], "programming_languages": [], "frameworks": [],
            "databases": [], "cloud": [], "tools": [], "domain": [], "soft_skills": [],
            "languages": [],
        }
        payload["certifications"] = []
        fake_provider.responses = [json.dumps(payload)]
        process_cv_file(db, path)

    # A near-duplicate of the first CV: same person, different file and wording.
    first = people[0]
    duplicate_body = CV_TEMPLATE.format(skills_line=", ".join(first["skills"]), **first)
    duplicate_body = duplicate_body.replace("Built", "Delivered")
    duplicate_path = make_cv(tmp_path, "ada_lovelace_resume_v2.txt", duplicate_body)

    payload = minimal_extraction()
    payload["candidate"].update(
        name="Ada Lovelace", email="ada@example.com", phone="+44 7700 900001",
        location="London, UK",
    )
    payload["professional"].update(
        current_job_title=first["title"], current_company=first["company"],
        industries=["Fintech"], total_experience_years=None,
    )
    payload["experience"] = [
        {"company": first["company"], "job_title": first["title"], "start_date": "March 2019",
         "end_date": None, "is_current": True, "location": None, "industry": "Fintech",
         "responsibilities": [], "achievements": [], "evidence": None}
    ]
    payload["education"] = []
    payload["skills"] = {
        "technical": first["skills"], "programming_languages": [], "frameworks": [],
        "databases": [], "cloud": [], "tools": [], "domain": [], "soft_skills": [], "languages": [],
    }
    payload["certifications"] = []
    fake_provider.responses = [json.dumps(payload)]
    process_cv_file(db, duplicate_path)

    db.commit()
    return db


@pytest.fixture
def job(seeded):
    extraction = JDExtraction(
        job_title="Senior Data Engineer",
        seniority="Senior",
        required_skills=["Python", "SQL", "AWS"],
        preferred_skills=["Snowflake", "Airflow"],
        minimum_experience_years=5.0,
        education_requirements=["Bachelor's degree"],
        industry_requirements=["Fintech"],
        certifications=[],
        responsibilities=["Build data pipelines"],
    )
    record = save_job_description(
        seeded, name="Senior Data Engineer", raw_text="...", extraction=extraction
    )
    score_all_candidates(seeded, record)
    seeded.commit()
    return record


class TestScoringAcrossCandidates:
    def test_every_candidate_is_scored(self, seeded, job):
        assert seeded.query(CandidateScore).filter_by(job_id=job.id).count() == 4

    def test_the_matching_profile_ranks_highest(self, seeded, job):
        results = search_candidates(seeded, SearchFilters(), job_id=job.id)
        assert results["candidates"][0]["name"] == "Ada Lovelace"
        assert results["candidates"][0]["rank"] == 1

    def test_the_mismatched_profile_ranks_lowest(self, seeded, job):
        results = search_candidates(seeded, SearchFilters(), job_id=job.id)
        assert results["candidates"][-1]["name"] == "Alan Turing"

    def test_rescoring_is_stable(self, seeded, job):
        before = [
            (s.candidate_id, s.overall_score)
            for s in seeded.query(CandidateScore).order_by(CandidateScore.candidate_id)
        ]
        score_all_candidates(seeded, job)
        seeded.commit()
        after = [
            (s.candidate_id, s.overall_score)
            for s in seeded.query(CandidateScore).order_by(CandidateScore.candidate_id)
        ]
        assert before == after

    def test_rescoring_makes_no_model_call(self, seeded, job, fake_provider):
        calls = len(fake_provider.calls)
        score_all_candidates(seeded, job)
        assert len(fake_provider.calls) == calls

    def test_every_score_carries_its_audit_trail(self, seeded, job):
        for score in seeded.query(CandidateScore).all():
            assert score.breakdown["arithmetic"]
            assert score.weights
            assert score.engine_version


class TestSearchAndFilter:
    def test_no_filters_returns_everyone(self, seeded, job):
        assert search_candidates(seeded, SearchFilters(), job_id=job.id)["total"] == 4

    def test_skill_filter_requires_every_skill_by_default(self, seeded, job):
        both = search_candidates(
            seeded, SearchFilters(skills=["Python", "AWS"], skills_match_all=True), job_id=job.id
        )
        assert {c["name"] for c in both["candidates"]} == {"Ada Lovelace"}

    def test_skill_filter_can_match_any(self, seeded, job):
        either = search_candidates(
            seeded, SearchFilters(skills=["AWS", "Kubernetes"], skills_match_all=False), job_id=job.id
        )
        assert {c["name"] for c in either["candidates"]} == {"Ada Lovelace", "Grace Hopper"}

    def test_minimum_score_filter(self, seeded, job):
        high = search_candidates(seeded, SearchFilters(minimum_score=50), job_id=job.id)
        assert all(c["ats_score"] >= 50 for c in high["candidates"])
        assert high["total"] < 4

    def test_location_filter_is_case_insensitive(self, seeded, job):
        results = search_candidates(seeded, SearchFilters(locations=["london"]), job_id=job.id)
        assert results["total"] == 2

    def test_education_level_includes_higher_levels(self, seeded, job):
        # Asking for Bachelors should still surface the Masters holder.
        results = search_candidates(
            seeded, SearchFilters(education_levels=["Bachelors"]), job_id=job.id
        )
        assert results["total"] >= 3

    def test_keyword_search_reaches_the_cv_text(self, seeded, job):
        results = search_candidates(seeded, SearchFilters(keywords=["Snowflake"]), job_id=job.id)
        assert results["total"] >= 1

    def test_shortlist_filter(self, seeded, job):
        candidate = seeded.query(Candidate).filter_by(name="Grace Hopper").one()
        update_candidate(seeded, candidate.id, is_shortlisted=True)
        seeded.commit()
        results = search_candidates(seeded, SearchFilters(shortlisted_only=True), job_id=job.id)
        assert results["total"] == 1
        assert results["candidates"][0]["name"] == "Grace Hopper"

    def test_pagination(self, seeded, job):
        page_one = search_candidates(seeded, SearchFilters(), job_id=job.id, page=1, page_size=2)
        page_two = search_candidates(seeded, SearchFilters(), job_id=job.id, page=2, page_size=2)
        assert page_one["pages"] == 2
        assert len(page_one["candidates"]) == 2
        assert page_one["candidates"][0]["rank"] == 1
        assert page_two["candidates"][0]["rank"] == 3
        assert not ({c["id"] for c in page_one["candidates"]} & {c["id"] for c in page_two["candidates"]})

    def test_sorting_by_experience(self, seeded, job):
        results = search_candidates(
            seeded, SearchFilters(), job_id=job.id, sort_by="total_experience_years", sort_desc=True
        )
        years = [c["total_experience_years"] for c in results["candidates"] if c["total_experience_years"]]
        assert years == sorted(years, reverse=True)

    def test_impossible_filter_returns_nothing_gracefully(self, seeded, job):
        results = search_candidates(
            seeded, SearchFilters(skills=["COBOL"], minimum_experience=40), job_id=job.id
        )
        assert results["total"] == 0
        assert results["candidates"] == []


class TestWildcardsInASearchTerm:
    """A term is matched literally, wildcard characters and all.

    SQL LIKE reads ``%`` as "anything" and ``_`` as "any one character". Typed
    into the search box they used to be handed straight to the database, so
    searching for "100%" returned every candidate on file.
    """

    @pytest.fixture
    def with_punctuation(self, seeded):
        """Give one candidate text that genuinely contains both characters."""
        candidate = seeded.query(Candidate).filter_by(name="Alan Turing").one()
        candidate.professional_summary = (
            "Cut cloud spend by 30% and renamed legacy_table across CI/CD."
        )
        seeded.commit()
        return seeded

    def test_a_percent_sign_matches_only_a_percent_sign(self, with_punctuation, job):
        results = search_candidates(
            with_punctuation, SearchFilters(keywords=["%"]), job_id=job.id
        )
        assert {c["name"] for c in results["candidates"]} == {"Alan Turing"}

    def test_an_underscore_matches_only_an_underscore(self, with_punctuation, job):
        results = search_candidates(
            with_punctuation, SearchFilters(keywords=["_"]), job_id=job.id
        )
        assert {c["name"] for c in results["candidates"]} == {"Alan Turing"}

    def test_a_percentage_is_findable(self, with_punctuation, job):
        results = search_candidates(
            with_punctuation, SearchFilters(keywords=["30%"]), job_id=job.id
        )
        assert {c["name"] for c in results["candidates"]} == {"Alan Turing"}

    def test_an_underscored_name_is_findable(self, with_punctuation, job):
        results = search_candidates(
            with_punctuation, SearchFilters(keywords=["legacy_table"]), job_id=job.id
        )
        assert {c["name"] for c in results["candidates"]} == {"Alan Turing"}

    def test_a_wildcard_inside_a_word_finds_nobody(self, with_punctuation, job):
        # Not a fuzzy search: "Lovel_ce" is a name nobody has.
        for term in ["Lovel_ce", "Lovel%ce", "legacy%table"]:
            results = search_candidates(
                with_punctuation, SearchFilters(keywords=[term]), job_id=job.id
            )
            assert results["total"] == 0, term

    def test_a_term_containing_the_escape_character_still_matches(
        self, with_punctuation, job
    ):
        # The escape character is itself a character people search for.
        results = search_candidates(
            with_punctuation, SearchFilters(keywords=["CI/CD"]), job_id=job.id
        )
        assert {c["name"] for c in results["candidates"]} == {"Alan Turing"}

    def test_a_wildcard_in_a_field_filter_matches_nothing(self, seeded, job):
        # The same hole existed in every filter that matches on a fragment.
        for filters in (
            SearchFilters(locations=["%"]),
            SearchFilters(companies=["_"]),
            SearchFilters(job_titles=["%"]),
            SearchFilters(institutions=["%"]),
            SearchFilters(degrees=["%"]),
        ):
            results = search_candidates(seeded, filters, job_id=job.id)
            assert results["total"] == 0, filters.model_dump(exclude_defaults=True)


class TestPhraseSearch:
    """A typed phrase is searched word by word, not as one string."""

    def test_a_phrase_finds_someone_matching_all_of_it(self, seeded, job):
        # Grace knows Python too, but works in Manchester.
        results = search_candidates(
            seeded, SearchFilters(keyword_query="python london"), job_id=job.id
        )
        assert {c["name"] for c in results["candidates"]} == {"Ada Lovelace"}

    def test_the_same_phrase_as_a_single_keyword_finds_nobody(self, seeded, job):
        """Why the two fields are separate, and what the fallback used to do.

        No field and no CV holds the string "python london", so the phrase has
        to be taken apart before it is of any use.
        """
        results = search_candidates(
            seeded, SearchFilters(keywords=["python london"]), job_id=job.id
        )
        assert results["total"] == 0

    def test_every_word_has_to_be_found(self, seeded, job):
        results = search_candidates(
            seeded, SearchFilters(keyword_query="snowflake manchester"), job_id=job.id
        )
        assert results["total"] == 0

    def test_filler_words_are_not_required(self, seeded, job):
        results = search_candidates(
            seeded,
            SearchFilters(keyword_query="show me someone who has worked with Kubernetes"),
            job_id=job.id,
        )
        assert {c["name"] for c in results["candidates"]} == {"Grace Hopper"}

    def test_a_quoted_phrase_must_appear_as_written(self, seeded, job):
        together = search_candidates(
            seeded, SearchFilters(keyword_query='"Senior Data Engineer"'), job_id=job.id
        )
        assert {c["name"] for c in together["candidates"]} == {"Ada Lovelace"}

        apart = search_candidates(
            seeded, SearchFilters(keyword_query='"data london"'), job_id=job.id
        )
        assert apart["total"] == 0

    def test_an_explicit_keyword_list_still_works(self, seeded, job):
        results = search_candidates(
            seeded, SearchFilters(keywords=["Snowflake"], keyword_query="london"), job_id=job.id
        )
        assert {c["name"] for c in results["candidates"]} == {"Ada Lovelace"}

    def test_an_empty_phrase_filters_nothing(self, seeded, job):
        results = search_candidates(seeded, SearchFilters(keyword_query="   "), job_id=job.id)
        assert results["total"] == 4


class TestQueryTerms:
    """The phrase-to-terms split on its own, without a database."""

    def test_a_sentence_becomes_its_content_words(self):
        assert keywords_from_query("senior python developer in London") == [
            "senior", "python", "developer", "London",
        ]

    def test_quantities_and_filler_are_dropped(self):
        assert keywords_from_query("5+ years experience with AWS and Kubernetes") == [
            "AWS", "Kubernetes",
        ]

    def test_a_quoted_phrase_is_one_term(self):
        assert keywords_from_query('"machine learning" engineer') == [
            "machine learning", "engineer",
        ]

    def test_punctuation_around_a_word_is_dropped(self):
        assert keywords_from_query("Data Engineer (remote), Manchester.") == [
            "Data", "Engineer", "remote", "Manchester",
        ]

    def test_tool_names_survive_intact(self):
        assert keywords_from_query("C++ C# node.js CI/CD front-end") == [
            "C++", "C#", "node.js", "CI/CD", "front-end",
        ]

    def test_a_standards_number_survives_but_a_quantity_does_not(self):
        assert keywords_from_query("ISO 9001 auditor") == ["ISO", "9001", "auditor"]
        assert keywords_from_query("10+ years") == ["10+ years"]

    def test_a_repeated_word_is_searched_once(self):
        assert keywords_from_query("python Python PYTHON developer") == [
            "python", "developer",
        ]

    def test_an_all_filler_phrase_falls_back_to_itself(self):
        # Never an empty filter, which would return the whole database as a
        # match for a question it could not answer.
        assert keywords_from_query("someone who can do it") == ["someone who can do it"]

    def test_the_number_of_terms_is_capped(self):
        many = " ".join(f"skill{index}" for index in range(40))
        assert len(keywords_from_query(many)) == 12

    def test_nothing_in_nothing_out(self):
        assert keywords_from_query(None) == []
        assert keywords_from_query("") == []
        assert keywords_from_query("   ") == []


class TestNaturalLanguageFallback:
    """What happens to a phrase when the model cannot be reached."""

    def _failing_call(self, monkeypatch):
        from backend.services.llm import factory
        from backend.services.llm.base import LLMUnavailableError

        def explode(*args, **kwargs):
            raise LLMUnavailableError("the model server is not running")

        monkeypatch.setattr(factory, "structured_call", explode)

    def test_the_phrase_is_split_into_terms(self, monkeypatch):
        self._failing_call(monkeypatch)
        filters, meta = natural_language_filters("senior python developer in London")

        assert meta["translated"] is False
        assert meta["terms"] == ["senior", "python", "developer", "London"]
        assert filters.keyword_query == "senior python developer in London"
        assert filters.keywords == []

    def test_the_fallback_filter_is_never_empty(self, monkeypatch):
        # An empty SearchFilters matches everyone, which would read as "all of
        # these people match your query".
        self._failing_call(monkeypatch)
        filters, _ = natural_language_filters("someone good")
        assert not filters.is_empty()

    def test_the_fallback_actually_finds_people(self, monkeypatch, seeded, job):
        self._failing_call(monkeypatch)
        filters, meta = natural_language_filters("python engineer based in London")
        results = search_candidates(seeded, filters, job_id=job.id)
        assert {c["name"] for c in results["candidates"]} == {"Ada Lovelace"}

    def test_a_model_that_translates_to_nothing_falls_back_too(
        self, monkeypatch, fake_provider
    ):
        fake_provider.install("{}")
        filters, meta = natural_language_filters("python developer in London")
        assert meta["translated"] is False
        assert meta["terms"] == ["python", "developer", "London"]
        assert filters.keyword_query == "python developer in London"


class TestDuplicateDetection:
    def test_finds_the_planted_duplicate(self, seeded):
        result = detect_duplicates(seeded)
        seeded.commit()
        assert result["pairs_found"] >= 1

        pairs = list_duplicates(seeded)
        names = {(p["candidate_a"]["name"], p["candidate_b"]["name"]) for p in pairs}
        assert ("Ada Lovelace", "Ada Lovelace") in names

    def test_the_pair_explains_itself(self, seeded):
        detect_duplicates(seeded)
        seeded.commit()
        pair = list_duplicates(seeded)[0]
        assert pair["reasons"]
        assert pair["similarity"] >= 70

    def test_distinct_people_are_not_paired(self, seeded):
        detect_duplicates(seeded)
        seeded.commit()
        for pair in list_duplicates(seeded):
            assert pair["candidate_a"]["name"] == pair["candidate_b"]["name"]

    def test_blocking_keeps_comparisons_below_the_full_cross_product(self, seeded):
        result = detect_duplicates(seeded)
        assert result["comparisons"] <= (result["candidates_scanned"] * (result["candidates_scanned"] - 1)) // 2

    def test_nothing_is_deleted(self, seeded):
        before = seeded.query(Candidate).count()
        detect_duplicates(seeded)
        seeded.commit()
        assert seeded.query(Candidate).count() == before

    def test_review_records_the_decision(self, seeded):
        detect_duplicates(seeded)
        seeded.commit()
        pair = list_duplicates(seeded)[0]
        review_duplicate(seeded, pair["id"], "confirmed")
        seeded.commit()
        assert duplicate_summary(seeded)["confirmed"] == 1
        # Still not deleted.
        assert seeded.query(Candidate).count() == 4

    def test_an_invalid_decision_is_refused(self, seeded):
        detect_duplicates(seeded)
        seeded.commit()
        pair = list_duplicates(seeded)[0]
        with pytest.raises(ValueError):
            review_duplicate(seeded, pair["id"], "deleted")

    def test_rescanning_does_not_create_repeat_pairs(self, seeded):
        detect_duplicates(seeded)
        seeded.commit()
        first = len(list_duplicates(seeded))
        detect_duplicates(seeded)
        seeded.commit()
        assert len(list_duplicates(seeded)) == first


class TestComparison:
    def test_two_candidates_compare(self, seeded, job):
        ids = [c.id for c in seeded.query(Candidate).limit(2)]
        result = compare_candidates(seeded, ids, job.id)
        assert len(result["candidates"]) == 2
        assert result["metrics"]

    def test_requires_between_two_and_five(self, seeded, job):
        ids = [c.id for c in seeded.query(Candidate).all()]
        with pytest.raises(ValueError):
            compare_candidates(seeded, ids[:1], job.id)
        with pytest.raises(ValueError):
            compare_candidates(seeded, list(range(9000, 9006)), job.id)

    def test_repeated_ids_are_deduplicated_rather_than_rejected(self, seeded, job):
        ids = [c.id for c in seeded.query(Candidate).limit(3)]
        result = compare_candidates(seeded, ids + ids, job.id)
        assert len(result["candidates"]) == 3

    def test_unknown_ids_are_reported(self, seeded, job):
        ids = [c.id for c in seeded.query(Candidate).limit(1)]
        with pytest.raises(ValueError) as exc:
            compare_candidates(seeded, ids + [9999], job.id)
        assert "could not be found" in str(exc.value)

    def test_common_and_unique_skills(self, seeded, job):
        ids = [
            seeded.query(Candidate).filter_by(name="Ada Lovelace").first().id,
            seeded.query(Candidate).filter_by(name="Grace Hopper").one().id,
        ]
        result = compare_candidates(seeded, ids, job.id)
        assert "Python" in result["common_skills"]
        unique = result["unique_skills"]
        assert any("AWS" in values for values in unique.values())

    def test_strongest_is_identified_on_score(self, seeded, job):
        ids = [c.id for c in seeded.query(Candidate).limit(3)]
        result = compare_candidates(seeded, ids, job.id)
        scored = [c for c in result["candidates"] if c["ats_score"] is not None]
        best = max(scored, key=lambda c: c["ats_score"])
        assert result["strongest"]["candidate_code"] == best["candidate_code"]

    def test_requirement_matrix_covers_every_job_skill(self, seeded, job):
        ids = [c.id for c in seeded.query(Candidate).limit(2)]
        result = compare_candidates(seeded, ids, job.id)
        requirements = {row["requirement"] for row in result["requirement_matrix"]}
        assert {"Python", "SQL", "AWS"} <= requirements


class TestExcelExport:
    EXPECTED_SHEETS = [
        "Dashboard", "Candidate Database", "Candidate Skills", "Employment History",
        "Education", "ATS Analysis", "Certifications", "Data Quality", "Processing Log",
    ]

    def test_workbook_has_every_sheet(self, seeded, job):
        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        workbook = load_workbook(result["path"])
        assert workbook.sheetnames == self.EXPECTED_SHEETS

    def test_main_sheet_headers_and_rows(self, seeded, job):
        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        sheet = load_workbook(result["path"])["Candidate Database"]
        headers = [cell.value for cell in sheet[1]]
        for required in ("Candidate ID", "Candidate Name", "ATS Score", "Recommendation",
                         "Total Experience", "Technical Skills", "Matched Skills", "Missing Skills"):
            assert required in headers
        assert sheet.max_row == 5  # header plus four candidates

    def test_rows_are_ranked_by_score(self, seeded, job):
        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        sheet = load_workbook(result["path"])["Candidate Database"]
        column = [cell.value for cell in sheet[1]].index("ATS Score") + 1
        scores = [sheet.cell(row=r, column=column).value for r in range(2, sheet.max_row + 1)]
        scores = [s for s in scores if s is not None]
        assert scores == sorted(scores, reverse=True)

    def test_formatting_is_applied(self, seeded, job):
        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        sheet = load_workbook(result["path"])["Candidate Database"]
        assert sheet.freeze_panes == "A2"
        assert len(sheet.tables) == 1
        assert sheet.conditional_formatting

    def test_score_band_text_accompanies_the_colour(self, seeded, job):
        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        sheet = load_workbook(result["path"])["Candidate Database"]
        headers = [cell.value for cell in sheet[1]]
        column = headers.index("Score Band") + 1
        bands = {sheet.cell(row=r, column=column).value for r in range(2, sheet.max_row + 1)}
        assert bands <= {"Excellent", "Strong", "Moderate", "Low", "Not scored"}

    def test_dashboard_carries_charts(self, seeded, job):
        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        dashboard = load_workbook(result["path"])["Dashboard"]
        assert len(dashboard._charts) >= 3

    def test_child_sheets_have_one_row_per_item(self, seeded, job):
        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        workbook = load_workbook(result["path"])
        assert workbook["Candidate Skills"].max_row > 5
        assert workbook["Employment History"].max_row > 4

    def test_shortlist_export_is_limited_to_the_shortlist(self, seeded, job):
        candidate = seeded.query(Candidate).filter_by(name="Grace Hopper").one()
        update_candidate(seeded, candidate.id, is_shortlisted=True)
        seeded.commit()

        result = export_candidates(seeded, scope="shortlist", job_id=job.id)
        seeded.commit()
        assert result["candidates"] == 1
        assert "Shortlisted" in result["file"]

    def test_filtered_export_respects_the_filter(self, seeded, job):
        result = export_candidates(
            seeded, scope="filtered", filters=SearchFilters(skills=["Kubernetes"]), job_id=job.id
        )
        seeded.commit()
        assert result["candidates"] == 1

    def test_selection_export(self, seeded, job):
        ids = [c.id for c in seeded.query(Candidate).limit(2)]
        result = export_candidates(seeded, scope="selection", candidate_ids=ids, job_id=job.id)
        seeded.commit()
        assert result["candidates"] == 2

    def test_exporting_nothing_is_a_clear_error(self, seeded, job):
        with pytest.raises(ValueError) as exc:
            export_candidates(
                seeded, scope="filtered", filters=SearchFilters(skills=["COBOL"]), job_id=job.id
            )
        assert "No candidates match" in str(exc.value)

    def test_formula_injection_is_neutralised(self, seeded, job):
        # A candidate whose name starts with "=" must not become a live formula.
        candidate = seeded.query(Candidate).first()
        candidate.name = "=1+1"
        seeded.commit()

        result = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        sheet = load_workbook(result["path"])["Candidate Database"]
        names = [sheet.cell(row=r, column=2).value for r in range(2, sheet.max_row + 1)]
        assert "=1+1" not in names
        assert "'=1+1" in names

    def test_a_second_export_does_not_overwrite_the_first(self, seeded, job):
        first = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        second = export_candidates(seeded, scope="all", job_id=job.id)
        seeded.commit()
        assert first["file"] != second["file"]
        assert Path(first["path"]).exists() and Path(second["path"]).exists()

    def test_export_without_a_job_still_works(self, seeded):
        result = export_candidates(seeded, scope="all", job_id=None)
        seeded.commit()
        sheet = load_workbook(result["path"])["Candidate Database"]
        headers = [cell.value for cell in sheet[1]]
        column = headers.index("Recommendation") + 1
        assert sheet.cell(row=2, column=column).value == "Not scored"


class TestJobRequirementHygiene:
    """A small model sometimes files a whole sentence under required_skills.

    Such a "skill" can never match any candidate, so it would silently penalise
    the entire pool on the heaviest-weighted dimension.
    """

    def _save(self, session, **overrides):
        payload = dict(
            job_title="Senior Data Engineer",
            required_skills=["Python", "SQL"],
            preferred_skills=[],
            minimum_experience_years=5.0,
        )
        payload.update(overrides)
        return save_job_description(
            session, name="Hygiene Test", raw_text="...", extraction=JDExtraction(**payload)
        )

    def test_an_education_sentence_moves_to_education(self, seeded):
        job = self._save(
            seeded,
            required_skills=[
                "Python", "SQL",
                "Bachelor's degree in Computer Science, Engineering or equivalent experience",
            ],
        )
        seeded.commit()

        from backend.services.matching.service import job_facts

        facts = job_facts(seeded, job)
        assert facts.required_skills == ["Python", "SQL"]
        assert any("Bachelor" in e for e in facts.education_requirements)
        assert job.minimum_education_rank == 3

    def test_a_long_non_education_sentence_is_dropped(self, seeded):
        job = self._save(
            seeded,
            required_skills=[
                "Python",
                "Proven ability to work independently in a fast paced startup environment",
            ],
        )
        seeded.commit()

        from backend.services.matching.service import job_facts

        assert job_facts(seeded, job).required_skills == ["Python"]

    def test_real_multi_word_skills_survive(self, seeded):
        job = self._save(
            seeded,
            required_skills=["Apache Airflow", "Microsoft SQL Server", "Amazon Web Services"],
        )
        seeded.commit()

        from backend.services.matching.service import job_facts

        # Canonicalised, but all three kept.
        assert len(job_facts(seeded, job).required_skills) == 3

    def test_the_pool_is_not_penalised_by_an_unmatchable_requirement(self, seeded):
        clean = self._save(seeded, required_skills=["Python", "SQL", "AWS"])
        score_all_candidates(seeded, clean)
        seeded.commit()
        best_clean = max(s.overall_score for s in seeded.query(CandidateScore).all())

        seeded.query(CandidateScore).delete()
        polluted = self._save(
            seeded,
            required_skills=[
                "Python", "SQL", "AWS",
                "Bachelor's degree in Computer Science or equivalent practical experience",
            ],
        )
        score_all_candidates(seeded, polluted)
        seeded.commit()
        best_polluted = max(s.overall_score for s in seeded.query(CandidateScore).all())

        assert best_polluted == pytest.approx(best_clean, abs=0.05)

    def test_a_certification_filed_as_a_skill_moves_to_certifications(self, seeded):
        job = self._save(seeded, required_skills=["Python"], preferred_skills=["AWS certification"])
        seeded.commit()

        from backend.services.matching.service import job_facts

        facts = job_facts(seeded, job)
        assert facts.required_skills == ["Python"]
        assert "AWS certification" not in facts.preferred_skills
        assert any("certification" in c.lower() for c in facts.certifications)

    def test_the_requirement_leaves_the_skills_dimension(self, seeded):
        job = self._save(seeded, required_skills=["Python"], preferred_skills=["AWS certification"])
        score_all_candidates(seeded, job)
        seeded.commit()

        score = seeded.query(CandidateScore).filter_by(job_id=job.id).first()
        skill_requirements = {
            m["requirement"]
            for m in (score.matched_requirements or []) + (score.missing_requirements or [])
            if m.get("type", "").endswith("skill")
        }
        assert "AWS certification" not in skill_requirements

    def test_a_held_certification_matches_a_loosely_worded_requirement(self):
        # The candidate's wording rarely matches the job's wording exactly.
        from backend.services.ats.scoring import CandidateFacts, JobFacts, score_candidate

        candidate = CandidateFacts(
            candidate_id=1,
            certifications=["AWS Certified Data Analytics - Specialty"],
            total_experience_years=6.0,
        )
        job = JobFacts(job_id=1, certifications=["AWS Certified Data Analytics"])
        result = score_candidate(candidate, job)
        assert result.components["certifications"].percentage == 100.0

    def test_an_unheld_certification_is_reported_missing(self):
        from backend.services.ats.scoring import CandidateFacts, JobFacts, score_candidate

        candidate = CandidateFacts(candidate_id=1, certifications=[], total_experience_years=6.0)
        job = JobFacts(job_id=1, certifications=["CISSP"])
        result = score_candidate(candidate, job)
        assert result.components["certifications"].percentage == 0.0
        assert "CISSP" in {m["requirement"] for m in result.missing_requirements}
