"""ATS scoring engine tests.

The engine is deterministic and never calls a model, so these tests assert exact
numbers and the fairness guarantees.
"""
from __future__ import annotations

import pytest

from backend.core.config import ATSSettings, ATSThresholds, ATSWeights, get_settings
from backend.services.ats.scoring import (
    SCORABLE_DIMENSIONS,
    CandidateFacts,
    JobFacts,
    recommendation_for,
    score_candidate,
)


@pytest.fixture
def job() -> JobFacts:
    return JobFacts(
        job_id=1,
        required_skills=["Python", "SQL", "AWS", "Snowflake", "Apache Airflow"],
        preferred_skills=["dbt", "Kafka", "Terraform"],
        minimum_experience_years=5.0,
        seniority="Senior",
        minimum_education_rank=3,
        education_requirements=["Bachelor's degree in Computer Science"],
        industry_requirements=["Fintech"],
        certifications=["AWS Certification"],
        job_title="Senior Data Engineer",
    )


@pytest.fixture
def perfect() -> CandidateFacts:
    return CandidateFacts(
        candidate_id=1,
        skills=[(n, "technical") for n in
                ["Python", "SQL", "AWS", "Snowflake", "Airflow", "dbt", "Kafka", "Terraform"]],
        total_experience_years=8.0,
        seniority_level="Senior",
        education_rank=5,
        highest_qualification="Masters",
        industries=["Fintech", "Payments"],
        certifications=["AWS Certified Data Analytics - Specialty"],
    )


@pytest.fixture
def weak() -> CandidateFacts:
    return CandidateFacts(
        candidate_id=2,
        skills=[("Java", "programming_languages"), ("Spring Boot", "frameworks")],
        total_experience_years=2.0,
        seniority_level="Junior",
        education_rank=3,
        highest_qualification="Bachelors",
        industries=["Insurance"],
        certifications=[],
    )


class TestOverallScore:
    def test_perfect_candidate_scores_100(self, perfect, job):
        result = score_candidate(perfect, job)
        assert result.overall == 100.0
        assert result.recommendation == "Strong Match"
        assert result.missing_requirements == []

    def test_weak_candidate_scores_low(self, weak, job):
        result = score_candidate(weak, job)
        assert result.overall < 40
        assert result.recommendation == "Low Match"

    def test_score_is_bounded(self, perfect, weak, job):
        for candidate in (perfect, weak):
            assert 0.0 <= score_candidate(candidate, job).overall <= 100.0

    def test_scoring_is_deterministic(self, perfect, job):
        first = score_candidate(perfect, job)
        second = score_candidate(perfect, job)
        assert first.overall == second.overall
        assert first.matched_requirements == second.matched_requirements

    def test_points_sum_to_the_overall_score(self, perfect, job):
        result = score_candidate(perfect, job)
        total = sum(c.points for c in result.components.values())
        assert round(total, 1) == result.overall


class TestSkillsComponent:
    def test_partial_match_is_proportional(self, job):
        # Three of five required, none of the preferred.
        candidate = CandidateFacts(
            candidate_id=3,
            skills=[("Python", "x"), ("SQL", "x"), ("AWS", "x")],
            total_experience_years=5.0, seniority_level="Senior", education_rank=3,
        )
        result = score_candidate(candidate, job)
        credit_available = 5 + 3 * get_settings().ats.preferred_skill_credit
        assert result.components["skills"].percentage == pytest.approx(
            (3 / credit_available) * 100, abs=0.1
        )

    def test_a_job_with_no_skills_does_not_penalise(self):
        empty_job = JobFacts(job_id=2)
        candidate = CandidateFacts(candidate_id=4, skills=[])
        result = score_candidate(candidate, empty_job)
        assert result.components["skills"].percentage == 100.0

    def test_alias_on_the_cv_satisfies_the_requirement(self, job):
        # The CV says "amazon web services"; the job asks for AWS.
        candidate = CandidateFacts(
            candidate_id=5, skills=[("AWS", "cloud")], total_experience_years=5.0,
        )
        matched = [m["requirement"] for m in score_candidate(candidate, job).matched_requirements]
        assert "AWS" in matched

    def test_extra_skills_become_additional_strengths(self, job):
        candidate = CandidateFacts(
            candidate_id=6,
            skills=[("Python", "x"), ("Kubernetes", "x"), ("Rust", "x")],
            total_experience_years=5.0,
        )
        result = score_candidate(candidate, job)
        assert set(result.additional_strengths) == {"Kubernetes", "Rust"}

    def test_preferred_skills_are_worth_less_than_required(self, job):
        only_required = CandidateFacts(candidate_id=7, skills=[("Python", "x")])
        only_preferred = CandidateFacts(candidate_id=8, skills=[("dbt", "x")])
        assert (score_candidate(only_required, job).components["skills"].percentage
                > score_candidate(only_preferred, job).components["skills"].percentage)


class TestExperienceComponent:
    def test_meeting_the_minimum_scores_full(self, job):
        candidate = CandidateFacts(candidate_id=9, total_experience_years=5.0)
        assert score_candidate(candidate, job).components["experience"].percentage == 100.0

    def test_exceeding_the_minimum_is_not_extra_credit(self, job):
        five = CandidateFacts(candidate_id=10, total_experience_years=5.0)
        twenty = CandidateFacts(candidate_id=11, total_experience_years=20.0)
        assert (score_candidate(five, job).components["experience"].percentage
                == score_candidate(twenty, job).components["experience"].percentage)

    def test_shortfall_scales_linearly(self, job):
        candidate = CandidateFacts(candidate_id=12, total_experience_years=2.5)
        assert score_candidate(candidate, job).components["experience"].percentage == 50.0

    def test_unknown_experience_scores_zero_and_is_explained(self, job):
        candidate = CandidateFacts(candidate_id=13, total_experience_years=None)
        component = score_candidate(candidate, job).components["experience"]
        assert component.percentage == 0.0
        assert "No experience could be determined" in component.explanation

    def test_relevant_experience_is_preferred_when_present(self, job):
        candidate = CandidateFacts(
            candidate_id=14, total_experience_years=10.0, relevant_experience_years=2.5
        )
        assert score_candidate(candidate, job).components["experience"].percentage == 50.0

    def test_no_relevant_experience_is_not_read_as_unknown(self, job):
        """Zero relevant years is an answer, not a missing value.

        "relevant or total" treated a genuine 0.0 as "not supplied" and scored
        the candidate on their total instead - so someone with ten years in an
        unrelated field scored as though all ten counted, which is the one case
        where the difference decides the ranking.
        """
        candidate = CandidateFacts(
            candidate_id=15, total_experience_years=10.0, relevant_experience_years=0.0
        )
        component = score_candidate(candidate, job).components["experience"]
        assert component.percentage == 0.0, (
            "ten unrelated years were counted as relevant experience"
        )


class TestSeniorityComponent:
    def test_exact_match(self, job):
        candidate = CandidateFacts(candidate_id=15, seniority_level="Senior")
        assert score_candidate(candidate, job).components["seniority"].percentage == 100.0

    def test_above_the_requirement_is_tapered_not_punished(self, job):
        candidate = CandidateFacts(candidate_id=16, seniority_level="Director")
        assert score_candidate(candidate, job).components["seniority"].percentage >= 75.0

    def test_below_the_requirement_is_penalised_by_distance(self, job):
        one_below = CandidateFacts(candidate_id=17, seniority_level="Mid")
        two_below = CandidateFacts(candidate_id=18, seniority_level="Junior")
        assert (score_candidate(one_below, job).components["seniority"].percentage
                > score_candidate(two_below, job).components["seniority"].percentage)

    def test_no_requirement_means_no_penalty(self):
        job_without = JobFacts(job_id=3, seniority=None)
        candidate = CandidateFacts(candidate_id=19, seniority_level="Junior")
        assert score_candidate(candidate, job_without).components["seniority"].percentage == 100.0

    def test_unknown_candidate_level_scores_the_midpoint(self, job):
        candidate = CandidateFacts(candidate_id=20, seniority_level=None)
        assert score_candidate(candidate, job).components["seniority"].percentage == 50.0


class TestEducationComponent:
    def test_exceeding_the_requirement_scores_full(self, job):
        candidate = CandidateFacts(candidate_id=21, education_rank=6, highest_qualification="Doctorate")
        assert score_candidate(candidate, job).components["education"].percentage == 100.0

    def test_below_the_requirement_is_partial(self, job):
        candidate = CandidateFacts(candidate_id=22, education_rank=2, highest_qualification="Diploma")
        percentage = score_candidate(candidate, job).components["education"].percentage
        assert 0 < percentage < 100

    def test_no_education_found(self, job):
        candidate = CandidateFacts(candidate_id=23, education_rank=0)
        assert score_candidate(candidate, job).components["education"].percentage == 0.0

    def test_no_requirement_means_no_penalty(self):
        job_without = JobFacts(job_id=4)
        candidate = CandidateFacts(candidate_id=24, education_rank=0)
        assert score_candidate(candidate, job_without).components["education"].percentage == 100.0


class TestWeights:
    def test_weights_change_the_score_without_new_data(self, job):
        candidate = CandidateFacts(
            candidate_id=25, skills=[("Python", "x")], total_experience_years=8.0,
            seniority_level="Senior", education_rank=5,
        )
        base = get_settings().ats
        skills_heavy = base.model_copy(update={
            "weights": ATSWeights(skills=80, experience=5, seniority=5,
                                  education=5, industry=3, certifications=2)
        })
        assert score_candidate(candidate, job, base).overall != score_candidate(
            candidate, job, skills_heavy
        ).overall

    def test_weights_that_do_not_total_100_are_renormalised(self, job, perfect):
        odd = ATSSettings(weights=ATSWeights(
            skills=70, experience=50, seniority=30, education=20, industry=20, certifications=10
        ))
        result = score_candidate(perfect, job, odd)
        assert round(sum(result.weights.values())) == 100
        assert result.overall <= 100.0

    def test_thresholds_are_configurable(self):
        strict = ATSSettings(thresholds=ATSThresholds(strong_match=95, recommended=90, consider=85))
        assert recommendation_for(92.0, strict) == "Recommended"
        assert recommendation_for(92.0, ATSSettings()) == "Strong Match"


class TestExplainability:
    def test_every_component_carries_an_explanation(self, perfect, job):
        result = score_candidate(perfect, job)
        for name, component in result.components.items():
            assert component.explanation, f"{name} has no explanation"
            assert component.detail, f"{name} has no detail"

    def test_breakdown_shows_the_arithmetic(self, perfect, job):
        breakdown = score_candidate(perfect, job).to_breakdown()
        assert len(breakdown["arithmetic"]) == len(SCORABLE_DIMENSIONS)
        assert breakdown["total_points"] == pytest.approx(breakdown["overall"], abs=0.05)
        assert "weights" in breakdown

    def test_matched_requirements_name_their_evidence(self, perfect, job):
        result = score_candidate(perfect, job)
        skill_matches = [m for m in result.matched_requirements if m["type"] == "required_skill"]
        assert skill_matches
        assert all(m.get("evidence") for m in skill_matches)

    def test_missing_requirements_are_listed(self, weak, job):
        missing = {m["requirement"] for m in score_candidate(weak, job).missing_requirements}
        assert "Python" in missing and "Snowflake" in missing


class TestFairness:
    def test_the_engine_only_reads_job_relevant_fields(self):
        # CandidateFacts is the whole surface the scorer can see. If a protected
        # attribute were ever added to the model, this test fails.
        allowed = {
            "candidate_id", "skills", "total_experience_years", "relevant_experience_years",
            "seniority_level", "education_rank", "highest_qualification", "industries",
            "certifications", "job_titles",
        }
        assert set(CandidateFacts.__dataclass_fields__) == allowed

    def test_no_protected_attribute_appears_in_the_fact_surface(self):
        forbidden = {
            "name", "gender", "age", "date_of_birth", "dob", "race", "ethnicity", "religion",
            "marital_status", "nationality", "disability", "photo", "photograph", "appearance",
            "email", "phone", "address", "location",
        }
        assert not (set(CandidateFacts.__dataclass_fields__) & forbidden)

    def test_identical_qualifications_score_identically(self, job):
        # Two candidates differing only in id score the same; nothing else can differ.
        facts = dict(
            skills=[("Python", "x"), ("SQL", "x")], total_experience_years=6.0,
            seniority_level="Senior", education_rank=3, industries=["Fintech"],
        )
        a = score_candidate(CandidateFacts(candidate_id=100, **facts), job)
        b = score_candidate(CandidateFacts(candidate_id=200, **facts), job)
        assert a.overall == b.overall
        assert a.to_breakdown()["components"] == b.to_breakdown()["components"]

    def test_the_scored_dimensions_are_the_declared_ones(self, perfect, job):
        assert set(score_candidate(perfect, job).components) == set(SCORABLE_DIMENSIONS)


class TestRecommendationBands:
    @pytest.mark.parametrize(
        "score,expected",
        [(100, "Strong Match"), (90, "Strong Match"), (89.9, "Recommended"),
         (80, "Recommended"), (79.9, "Consider"), (70, "Consider"), (69.9, "Low Match"), (0, "Low Match")],
    )
    def test_default_bands(self, score, expected):
        assert recommendation_for(score, ATSSettings()) == expected


class TestOnlyWhatTheJobAskedForCounts:
    """A dimension the job says nothing about must not award its points.

    Four of the six used to return a full hundred per cent when the job stated
    no requirement, so a job naming only skills and experience gave away forty
    of the hundred before any CV was read. A sales manager with none of the five
    required skills reached the sixties and was offered to the recruiter as
    worth considering.
    """

    @pytest.fixture
    def sparse_job(self) -> JobFacts:
        """What most job descriptions actually state: skills and experience."""
        return JobFacts(
            job_id=2,
            required_skills=["Python", "SQL", "AWS", "Snowflake", "Apache Airflow"],
            minimum_experience_years=5.0,
            job_title="Senior Data Engineer",
        )

    @pytest.fixture
    def wrong_field(self) -> CandidateFacts:
        """Experienced, qualified, and in the wrong line of work entirely."""
        return CandidateFacts(
            candidate_id=20,
            skills=[(n, "technical") for n in
                    ["Negotiation", "Key Account Management", "Salesforce", "Forecasting"]],
            total_experience_years=12.0,
            relevant_experience_years=0.0,
            seniority_level="Senior",
            education_rank=5,
            highest_qualification="Masters",
            industries=["Retail"],
            certifications=["Certified Sales Professional"],
        )

    def test_a_candidate_with_none_of_the_required_skills_scores_low(
        self, sparse_job, wrong_field
    ):
        result = score_candidate(wrong_field, sparse_job)
        assert result.overall < 40, (
            f"scored {result.overall} with 0 of 5 required skills: "
            f"{ {k: round(c.points, 1) for k, c in result.components.items()} }"
        )

    def test_the_unstated_dimensions_contribute_nothing(self, sparse_job, wrong_field):
        components = score_candidate(wrong_field, sparse_job).components
        for name in ("seniority", "education", "industry", "certifications"):
            assert components[name].applicable is False, name
            assert components[name].weight == 0.0, name
            assert components[name].points == 0.0, name

    def test_the_stated_dimensions_carry_the_whole_hundred(self, sparse_job, perfect):
        components = score_candidate(perfect, sparse_job).components
        stated = [c for c in components.values() if c.applicable]
        assert {c.name for c in stated} == {"skills", "experience"}
        assert round(sum(c.weight for c in stated), 2) == 100.0

    def test_a_candidate_who_does_meet_a_sparse_job_still_scores_full(
        self, sparse_job, perfect
    ):
        # Renormalising must not cost a genuine match its score.
        assert score_candidate(perfect, sparse_job).overall == 100.0

    def test_a_fully_stated_job_is_unchanged(self, job, perfect):
        # Every dimension stated: nothing to renormalise, nothing to exclude.
        result = score_candidate(perfect, job)
        assert all(c.applicable for c in result.components.values())
        assert round(sum(c.weight for c in result.components.values()), 2) == 100.0

    def test_a_job_that_states_nothing_cannot_rank_anyone(self, perfect):
        """Everyone used to score a hundred, which reads as a strong match."""
        empty = JobFacts(job_id=3, job_title="Open application")
        result = score_candidate(perfect, empty)
        assert result.overall == 0.0
        assert not any(c.applicable for c in result.components.values())
