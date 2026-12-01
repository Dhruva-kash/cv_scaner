"""Deterministic calculation tests: dates, experience, skills, education, seniority."""
from __future__ import annotations

import pytest

from backend.services.normalization.dates import (
    compute_experience,
    format_duration,
    merge_intervals,
    parse_date_token,
    parse_period,
    total_months,
)
from backend.services.normalization.education import (
    extract_specialization,
    highest_education,
    normalize_degree,
    parse_requirement_level,
)
from backend.services.normalization.seniority import (
    infer_seniority,
    seniority_from_title,
    seniority_rank,
)
from backend.services.normalization.skills import (
    concrete_skills_in_text,
    normalize_skill,
    normalize_skill_with_category,
    skill_appears_in_text,
    skills_match,
    unsupported_skills_in_text,
)
from backend.services.normalization.validators import (
    check_candidate_quality,
    normalize_phone,
    validate_email,
    validate_url,
)


class TestDateParsing:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("June 2019", (2019, 6)),
            ("Jun 2019", (2019, 6)),
            ("Jun. 2019", (2019, 6)),
            ("06/2019", (2019, 6)),
            ("2019-06", (2019, 6)),
            ("2019/06/15", (2019, 6)),
            ("15/06/2019", (2019, 6)),
            ("Q3 2019", (2019, 7)),
            ("Summer 2019", (2019, 6)),
            ("September, 2021", (2021, 9)),
        ],
    )
    def test_parses_common_formats(self, text, expected):
        assert parse_date_token(text) == expected

    def test_bare_year_start_versus_end(self):
        assert parse_date_token("2019", is_end=False) == (2019, 1)
        assert parse_date_token("2019", is_end=True) == (2019, 12)

    @pytest.mark.parametrize("text", ["Present", "current", "Till Date", "ongoing"])
    def test_present_resolves_to_today(self, text):
        from datetime import date

        today = date.today()
        assert parse_date_token(text) == (today.year, today.month)

    @pytest.mark.parametrize("text", [None, "", "not stated", "sometime", "N/A"])
    def test_unparseable_returns_none(self, text):
        assert parse_date_token(text) is None

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("Jan'19", (2019, 1)),
            ("Jan’19", (2019, 1)),
            ("Jan-19", (2019, 1)),
            ("Mar 21", (2021, 3)),
            ("Sept'98", (1998, 9)),
            ("06/19", (2019, 6)),
        ],
    )
    def test_two_digit_years(self, text, expected):
        # These used to leave the role undated, so it vanished from total experience.
        assert parse_date_token(text) == expected

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("03.2019", (2019, 3)),
            # Year first with a dot, as many Asian and some European CVs write it.
            ("2019.03", (2019, 3)),
            ("2019.3", (2019, 3)),
            ("März 2019", (2019, 3)),
            ("Okt. 2015", (2015, 10)),
            ("août 2020", (2020, 8)),
            ("septiembre 2018", (2018, 9)),
            ("maio 2017", (2017, 5)),
        ],
    )
    def test_dates_in_other_languages(self, text, expected):
        # CV dates are copied as written, so these arrive untranslated.
        assert parse_date_token(text) == expected

    @pytest.mark.parametrize("text", ["heute", "bis heute", "aktuell", "actualidad", "presente", "aujourd'hui"])
    def test_present_in_other_languages(self, text):
        from datetime import date

        assert parse_date_token(text, is_end=True) == (date.today().year, date.today().month)


class TestPeriods:
    def test_inclusive_month_count(self):
        # January to March inclusive is three months, as a person would read it.
        _, _, months = parse_period("Jan 2020", "Mar 2020")
        assert months == 3

    def test_open_ended_without_current_flag_is_not_extrapolated(self):
        start, end, months = parse_period("Jan 2020", None, is_current=False)
        assert start is not None
        assert end is None and months is None

    def test_current_role_runs_to_today(self):
        _, _, months = parse_period("Jan 2020", None, is_current=True)
        assert months is not None and months > 12

    def test_range_in_a_single_field(self):
        _, _, months = parse_period("June 2019 - May 2022", None)
        assert months == 36

    @pytest.mark.parametrize(
        "text,months",
        [("June 2019-May 2022", 36), ("2019-2021", 36), ("Jan'19 - Mar'21", 27), ("Jan-19 - Mar-21", 27),
         ("2019.03 - 2021.07", 29)],
    )
    def test_range_forms_in_a_single_field(self, text, months):
        assert parse_period(text, None)[2] == months

    def test_hyphenated_start_with_present_runs_to_today(self):
        from datetime import date

        today = date.today()
        expected = (today.year - 2019) * 12 + today.month
        assert parse_period("Jan-19 - Present", None)[2] == expected

    def test_a_range_in_the_start_field_wins_over_a_duplicated_end(self):
        # Read as starting today, this role used to count as a single month.
        _, _, with_end = parse_period("2019 - Present", "Present")
        _, _, without_end = parse_period("2019 - Present", None)
        assert with_end == without_end > 12 * 7

    def test_a_single_iso_date_is_not_mistaken_for_a_range(self):
        start, end, months = parse_period("2019-06", None, is_current=False)
        assert start is not None
        assert end is None and months is None

    def test_reversed_dates_are_read_in_the_order_they_were_meant(self):
        """A transposed pair is a typing slip, so it is read the right way round.

        The profile still names it, through the dates_run_backwards flag, so
        nothing is added quietly. Excluding it outright would understate a
        candidate whose CV has the two dates the wrong way about.
        """
        _, _, months = parse_period("Dec 2020", "Jan 2019")
        assert months is not None and months > 0

    def test_a_span_longer_than_a_career_is_not_counted(self):
        """The guide's promise that such a span is not counted, now kept.

        There was no cap at all: "1905 - Present" read off a page produced a
        hundred and twenty-one years of experience.
        """
        start, end, months = parse_period("1905", "present")
        assert months is None
        assert start is not None and end is not None

    def test_a_transposition_that_is_still_impossible_is_not_counted(self):
        # Swapped it spans seventy-four years, so the cap refuses it.
        _, _, months = parse_period("March 2024", "May 1950")
        assert months is None

    def test_a_long_but_possible_tenure_still_counts(self):
        # The cap must not reject a real forty-year career.
        _, _, months = parse_period("Jan 1990", "Dec 2029")
        assert months is not None and months > 400

    def test_missing_start_yields_nothing(self):
        assert parse_period(None, "Jan 2020") == (None, None, None)


class TestExperienceCalculation:
    def test_sequential_roles_sum(self):
        result = compute_experience([
            {"start_date": "Jan 2015", "end_date": "Dec 2016", "is_current": False},
            {"start_date": "Jan 2017", "end_date": "Dec 2018", "is_current": False},
        ])
        assert result["total_years"] == 4.0
        assert result["gap_months"] == 0

    def test_overlapping_roles_are_counted_once(self):
        # Three years plus a concurrent 19-month role is still three years.
        result = compute_experience([
            {"start_date": "Jan 2020", "end_date": "Dec 2022", "is_current": False},
            {"start_date": "Jun 2021", "end_date": "Dec 2022", "is_current": False},
        ])
        assert result["total_years"] == 3.0

    def test_gaps_are_reported_not_counted(self):
        result = compute_experience([
            {"start_date": "Jan 2015", "end_date": "Dec 2016", "is_current": False},
            {"start_date": "Jan 2020", "end_date": "Dec 2021", "is_current": False},
        ])
        assert result["total_years"] == 4.0
        assert result["span_years"] == 7.0
        assert result["gap_months"] == 36

    def test_undated_roles_are_excluded_and_counted(self):
        result = compute_experience([
            {"start_date": "Jan 2020", "end_date": "Dec 2021", "is_current": False},
            {"start_date": None, "end_date": None, "is_current": False},
        ])
        assert result["total_years"] == 2.0
        assert result["undated_roles"] == 1
        assert result["dated_roles"] == 1

    def test_no_roles(self):
        result = compute_experience([])
        assert result["total_years"] == 0.0
        assert result["total_months"] == 0

    def test_adjacent_roles_merge_without_a_phantom_gap(self):
        merged = merge_intervals([(0, 11), (12, 23)])
        assert merged == [(0, 23)]
        assert total_months([(0, 11), (12, 23)]) == 24

    def test_a_role_starting_in_the_future_does_not_shrink_the_total(self):
        # Clamping its end to today used to leave a negative interval that was
        # subtracted from everything else.
        from datetime import date

        next_year = date.today().year + 1
        result = compute_experience([
            {"start_date": "Jan 2020", "end_date": "Dec 2020", "is_current": False},
            {"start_date": f"Jan {next_year}", "end_date": f"Dec {next_year}", "is_current": False},
        ])
        assert result["total_months"] == 12
        assert result["relevant_months"] == 12


class TestRelevantExperience:
    CAREER_CHANGE = [
        {"start_date": "Jan 2015", "end_date": "Dec 2016", "is_current": False, "is_relevant": False},
        {"start_date": "Jan 2017", "end_date": "Dec 2020", "is_current": False, "is_relevant": True},
    ]

    def test_a_role_outside_the_main_field_is_left_out(self):
        result = compute_experience(self.CAREER_CHANGE)
        assert result["total_years"] == 6.0
        assert result["relevant_years"] == 4.0

    def test_roles_the_model_did_not_judge_count_as_relevant(self):
        roles = [dict(role, is_relevant=None) for role in self.CAREER_CHANGE]
        result = compute_experience(roles)
        assert result["relevant_years"] == result["total_years"] == 6.0

    def test_contradictory_marks_are_ignored(self):
        # Every role "outside the main field" cannot be true, so the marks are ignored.
        roles = [dict(role, is_relevant=False) for role in self.CAREER_CHANGE]
        result = compute_experience(roles)
        assert result["relevant_years"] == result["total_years"]

    @pytest.mark.parametrize("flags", [(True, True), (True, False), (False, True), (None, False), (False, None)])
    def test_relevant_never_exceeds_total(self, flags):
        roles = [
            {"start_date": "Jan 2015", "end_date": "Dec 2018", "is_current": False, "is_relevant": flags[0]},
            {"start_date": "Jun 2017", "end_date": "Dec 2021", "is_current": False, "is_relevant": flags[1]},
        ]
        result = compute_experience(roles)
        assert 0 < result["relevant_months"] <= result["total_months"]

    def test_stored_interval_matches_the_extraction_count(self):
        from backend.services.normalization.dates import stored_interval

        start, end, months = parse_period("Jun 2019", "May 2022")
        assert stored_interval("2019-06", months) == (start, end)
        assert stored_interval(None, months) is None
        assert stored_interval("2019-06", 0) is None


class TestDurationFormatting:
    @pytest.mark.parametrize(
        "months,expected",
        [(None, "Not stated"), (0, "Less than a month"), (1, "1 mo"),
         (12, "1 yr"), (18, "1 yr 6 mos"), (25, "2 yrs 1 mo")],
    )
    def test_human_readable(self, months, expected):
        assert format_duration(months) == expected


class TestSkillNormalization:
    @pytest.mark.parametrize(
        "raw,canonical,category",
        [
            ("Java Script", "JavaScript", "programming_languages"),
            ("JS", "JavaScript", "programming_languages"),
            ("python3", "Python", "programming_languages"),
            ("Strong Python skills", "Python", "programming_languages"),
            ("amazon web services", "AWS", "cloud"),
            ("postgres", "PostgreSQL", "databases"),
            ("k8s", "Kubernetes", "tools"),
            ("Microsoft Excel", "Excel", "tools"),
            ("scikit learn", "scikit-learn", "frameworks"),
            ("Golang", "Go", "programming_languages"),
        ],
    )
    def test_canonicalises_and_categorises(self, raw, canonical, category):
        name, cat, recognised = normalize_skill(raw)
        assert name == canonical
        assert cat == category
        assert recognised is True

    def test_canonical_table_overrides_a_wrong_model_category(self):
        # A small model files everything under "technical"; the table corrects it.
        name, category, _ = normalize_skill_with_category("AWS", "technical")
        assert (name, category) == ("AWS", "cloud")

    def test_unknown_skill_is_kept_with_its_original_wording(self):
        name, category, recognised = normalize_skill("Proprietary Widget Framework")
        assert name == "Proprietary Widget Framework"
        assert category == "technical"
        assert recognised is False

    @pytest.mark.parametrize("raw,category", [
        # Non-technical skills the table does not list, which used to be filed
        # as technical because that was the fallback for anything unknown.
        ("Stakeholder communication", "soft_skills"),
        ("Willingness to learn quickly", "soft_skills"),
        ("Conflict handling in teams", "soft_skills"),
        ("Nordic market knowledge", "domain"),
        ("Tender documentation", "domain"),
        ("Bespoke widget integration", "technical"),
        # Read off a real CV: filed as business knowledge before the cue.
        ("AI tools", "technical"),
        ("Low-code app building", "technical"),
        ("Hydraulic rig maintenance", "technical"),
        # A single word shaped like a product name is software, not a practice.
        ("Rhino3D", "tools"),
        ("MyCompanyERP", "tools"),
    ])
    def test_an_unlisted_skill_is_categorised_from_its_wording(self, raw, category):
        name, found, recognised = normalize_skill(raw)
        assert (name, found, recognised) == (raw, category, False)

    @pytest.mark.parametrize("raw,declared,category", [
        # A cue in the wording beats whatever bucket the model chose.
        ("Cross-team communication", "technical", "soft_skills"),
        ("Procurement of spare parts", "technical", "domain"),
        # "technical" is the catch-all a small model reaches for, so it counts
        # as no opinion at all.
        ("WidgetSuite3", "technical", "tools"),
        # No cue and a real opinion from the model: the model is kept.
        ("Widgetry", "domain", "domain"),
    ])
    def test_the_wording_beats_the_models_own_category(self, raw, declared, category):
        assert normalize_skill_with_category(raw, declared)[1] == category

    def test_a_spoken_language_is_never_a_technical_skill(self):
        for language in ("Norwegian", "Urdu", "Sign language"):
            assert normalize_skill(language)[1] == "languages"

    @pytest.mark.parametrize("raw,expected", [
        ("Python development", "Python"),
        ("Java Developer", "Java"),
        # Used to lose their last word: "Business", "Research and".
        ("Business Development", "Business Development"),
        ("Research and Development", "Research and Development"),
        ("Web Development", "Web Development"),
    ])
    def test_a_trailing_word_is_dropped_only_to_reach_a_known_skill(self, raw, expected):
        assert normalize_skill(raw)[0] == expected

    @pytest.mark.parametrize("cv,listed", [
        ("CONOCIMIENTOS\nSAP S/4HANA, ABAP, Scrum, Jira\n\nCERTIFICACIONES\nPMP", ["SAP S/4HANA", "ABAP", "Scrum", "Jira"]),
        ("Skills: Python, SQL, Airflow\nCertifications: AWS", ["Python", "SQL", "Airflow"]),
        ("Kenntnisse\nProgrammiersprachen: Java, Python\nZertifikate: CPSA-F", ["Java", "Python"]),
        ("TECHNICAL SKILLS\nJava, Kafka\nCERTIFICATIONS\nOracle Certified Professional, Java SE 11", ["Java", "Kafka"]),
        # One per line: only recognised skills, so a line of prose never becomes one.
        ("SKILLS\nFigma\nSomething Bespoke\n\nEDUCATION", ["Figma"]),
        ("SKILLS\nI am a strong communicator who enjoys working with people.", []),
        ("EXPERIENCE\nPython, SQL and Airflow pipelines", []),
        # A heading with neither capitals nor a colon - how a PDF usually hands
        # one over - still ends the list. The prose beneath it used to be read
        # as skills: "Identified", "screened", "independently", "Jakarta".
        ("Skills\nMarket Entry, Executive Reporting\nProfessional Experience\n"
         "- Identified, screened, and engaged 50+ partners, independently",
         ["Market Entry", "Executive Reporting"]),
        ("Skills\nJava, Docker\nEducation\nB.Tech, Symbiosis Institute of Technology, 2026",
         ["Java", "Docker"]),
        # A skills row that merely contains a section's word is still a row.
        ("Skills\nProject Management, Interest rate modelling",
         ["Project Management", "Interest rate modelling"]),
    ])
    def test_the_cvs_own_skills_list_is_read(self, cv, listed):
        from backend.services.normalization.skills import skills_listed_in_text

        assert skills_listed_in_text(cv) == listed

    @pytest.mark.parametrize("raw,language,level", [
        ("English - Native", "English", "Native"),
        ("Norwegian - A2", "Norwegian", "A2"),
        ("Arabic - Intermediate Proficiency", "Arabic", "Intermediate Proficiency"),
        ("English (C1)", "English", "C1"),
        ("German: fluent", "German", "fluent"),
        ("Slovak (Native)", "Slovak", "Native"),
        ("English", "English", None),
        # Not languages, so they are left for the ordinary skill path.
        ("Excel (Advanced)", "Excel (Advanced)", None),
        ("Python (Pandas)", "Python (Pandas)", None),
    ])
    def test_a_language_keeps_its_level_beside_it(self, raw, language, level):
        from backend.services.normalization.skills import split_language_level

        assert split_language_level(raw) == (language, level)

    def test_the_cvs_own_languages_section_is_read(self):
        from backend.services.normalization.skills import languages_listed_in_text

        cv = (
            "Jonas Berg\nSkills\nMarket Entry, Excel\n"
            "Languages\nEnglish - Native, French - Native, Norwegian - A2\n"
            "Interests\nPhotography\n"
        )
        assert languages_listed_in_text(cv) == [
            ("English", "Native"), ("French", "Native"), ("Norwegian", "A2"),
        ]

    def test_a_language_named_in_passing_is_not_a_language_skill(self):
        from backend.services.normalization.skills import languages_listed_in_text

        prose = "Worked with Lithuanian suppliers and Czech partners while based in Prague."
        assert languages_listed_in_text(prose) == []

    @pytest.mark.parametrize("raw,extra", [
        ("CRM (Salesforce)", ["Salesforce"]),
        ("Python (Pandas)", ["Pandas"]),
        # A qualifier is still only a qualifier.
        ("Excel (Advanced)", []),
        ("Java (8, 11)", []),
    ])
    def test_a_skill_inside_a_parenthesis_is_kept_too(self, raw, extra):
        from backend.services.normalization.skills import skills_in_parentheses

        assert skills_in_parentheses(raw) == extra

    @pytest.mark.parametrize("name,others,dropped", [
        ("DB", ["Qdrant DB", "MongoDB"], True),
        ("Learning", ["Machine Learning", "Python"], True),
        ("business", ["Business Analysis"], True),
        ("Management", ["Project Management"], True),
        # Nothing longer mentions it, so it stands on its own.
        ("Management", ["Python", "Excel"], False),
        # An abbreviation is the exception: "DB" means nothing either way, and
        # a CV wrapping "Qdrant DB" across two lines put it on a profile.
        ("DB", ["MongoDB"], True),
        # Never a fragment: a real skill of its own.
        ("Python", ["PyTorch", "Python"], False),
        ("Excel", ["Advanced Excel"], False),
    ])
    def test_a_generic_word_is_dropped_only_beside_the_phrase_it_came_from(
        self, name, others, dropped
    ):
        from backend.services.normalization.skills import is_generic_fragment

        assert is_generic_fragment(name, others) is dropped

    @pytest.mark.parametrize("entries,dropped", [
        # A half of a compound, beside the compound the CV also wrote out.
        ([("Business Case", False), ("Business Case Modeling", False)], ["Business Case"]),
        # A rating of a skill is that skill, not a second one.
        ([("Excel", True), ("Advanced Excel", False)], ["Advanced Excel"]),
        ([("Communication", True), ("Effective Communication", False)], ["Effective Communication"]),
        # A technique of its own stays, however much it reads like a longer
        # spelling of the skill inside it.
        ([("Data Analysis", True), ("Exploratory Data Analysis", False)], []),
        ([("Power BI", True), ("Power BI Dashboarding", False)], []),
        # Two names the canonical table knows are two real skills.
        ([("SQL", True), ("Microsoft SQL Server", True)], []),
        # Nothing to compare.
        ([("Python", True)], []),
    ])
    def test_a_skill_said_twice_keeps_the_better_name(self, entries, dropped):
        from backend.services.normalization.skills import redundant_variant_names

        assert redundant_variant_names(entries) == dropped

    def test_a_generic_abbreviation_is_never_a_skill_on_its_own(self):
        """A CV wrapped "Qdrant DB" across two lines and "DB" became a skill."""
        from backend.services.normalization.skills import is_generic_fragment

        assert is_generic_fragment("DB", []) is True
        assert is_generic_fragment("db", ["MongoDB"]) is True
        # A generic word long enough to mean something still needs the phrase.
        assert is_generic_fragment("Analytics", []) is False

    def test_a_wrapped_database_name_is_one_skill(self):
        from backend.services.normalization.skills import normalize_skill

        assert normalize_skill("Qdrant DB")[:2] == ("Qdrant", "databases")
        assert normalize_skill("Qdrant")[:2] == ("Qdrant", "databases")
        assert normalize_skill("Qdrant vector database")[:2] == ("Qdrant", "databases")

    @pytest.mark.parametrize("word,prose", [
        ("screened", True),
        ("actionable", True),
        ("independently", True),
        # A skills list keeps its capitals, and all of these are real skills.
        ("Identified", False),
        ("Adaptable", False),
        ("Creative", False),
        ("Assembly", False),
        ("Supply", False),
        # Nor is a tool whose own name is lower case.
        ("pandas", False),
        ("pydantic", False),
        ("Marketing", False),
        ("Testing", False),
        ("Data-driven decision making", False),
    ])
    def test_a_word_out_of_a_sentence_is_not_mistaken_for_a_skill(self, word, prose):
        from backend.services.normalization.skills import looks_like_prose

        assert looks_like_prose(word) is prose

    @pytest.mark.parametrize("raw,parts", [
        ("HTML / CSS", ["HTML", "CSS"]),
        ("Python, SQL", ["Python", "SQL"]),
        ("AWS/GCP", ["AWS", "GCP"]),
        ("Figma & Sketch", ["Figma", "Sketch"]),
        ("C/C++", ["C", "C++"]),
        ("CI/CD", ["CI/CD"]),
        ("PL/SQL", ["PL/SQL"]),
        ("A/B Testing", ["A/B Testing"]),
        ("UI/UX", ["UI/UX"]),
        ("R&D", ["R&D"]),
        # Both halves are known skills now, and a JD asking for either matches.
        ("Sales and Marketing", ["Sales", "Marketing"]),
        ("Microsoft Office (Word/Excel)", ["Microsoft Office (Word/Excel)"]),
    ])
    def test_compound_skills_split_only_into_known_skills(self, raw, parts):
        from backend.services.normalization.skills import split_compound_skill

        assert split_compound_skill(raw) == parts

    @pytest.mark.parametrize(
        "a,b,expected",
        [
            ("Java Script", "JavaScript", True),
            ("Python", "python3", True),
            ("postgres", "PostgreSQL", True),
            ("Java", "JavaScript", False),
            ("R", "Ruby", False),
            ("Go", "Golang", True),
            ("AWS", "Azure", False),
        ],
    )
    def test_matching(self, a, b, expected):
        assert skills_match(a, b) is expected


class TestSkillGrounding:
    TEXT = "Skills: Python, SQL, AWS, Docker. Built services in C++ and .NET with Node.js and Go."

    @pytest.mark.parametrize("skill", ["Python", "SQL", "AWS", "Docker", "C++", ".NET", "Node.js", "Go"])
    def test_present_skills_verify(self, skill):
        canonical, _, _ = normalize_skill(skill)
        assert skill_appears_in_text(canonical, skill, self.TEXT) is True

    @pytest.mark.parametrize("skill", ["Oracle", "Tableau", "Kubernetes", "MongoDB", "Java"])
    def test_absent_skills_are_rejected(self, skill):
        canonical, _, _ = normalize_skill(skill)
        assert skill_appears_in_text(canonical, skill, self.TEXT) is False

    def test_alias_on_the_cv_verifies_the_canonical_name(self):
        # The CV says "amazon web services"; the stored skill is "AWS".
        assert skill_appears_in_text("AWS", "AWS", "Experienced with amazon web services") is True

    def test_no_source_text_does_not_reject(self):
        assert skill_appears_in_text("Python", "Python", "") is True


class TestToolsNamedOnlyInProse:
    """The sweep that catches a tool named in an experience bullet and nowhere else.

    A real CV read twice gave Docker both times, because it is in the skills
    list, and FastAPI and PostgreSQL only once, because they are named in a
    bullet. These are the rules that make sweeping the body safe enough to
    close that gap.
    """

    BULLET = (
        "Developed backend services using FastAPI, PostgreSQL and Docker for "
        "async task processing and data ETL."
    )

    @staticmethod
    def found(text):
        return {name for name, _ in concrete_skills_in_text(text)}

    def test_a_tool_named_only_in_a_bullet_is_found(self):
        assert {"FastAPI", "PostgreSQL", "Docker"} <= self.found(self.BULLET)

    def test_the_category_comes_with_the_name(self):
        assert dict(concrete_skills_in_text(self.BULLET))["PostgreSQL"] == "databases"

    def test_practice_phrases_in_prose_are_not_skills(self):
        # Paraphrase, not a tool claim: harvesting it would put a skill on the
        # profile that the candidate never made.
        text = "Responsible for data management, project management and problem solving."
        assert self.found(text) == set()

    @pytest.mark.parametrize(
        "text",
        [
            "Joined in Spring 2024 and left in Spring 2025.",
            "I would like to express my interest in this role.",
            "Helped spark innovation across the team.",
            "Known for a swift response to incidents.",
            "Wrote a lambda to sort the records.",
        ],
    )
    def test_product_names_that_are_ordinary_words_too_are_left_alone(self, text):
        assert self.found(text) == set()

    def test_a_distinctive_spelling_of_such_a_product_still_counts(self):
        # "express" on its own is ignored; "Express.js" is unmistakable.
        assert "Express.js" in self.found("Built with Node.js, Express.js and MongoDB Atlas.")

    def test_a_skill_named_only_in_a_web_address_is_not_a_claim(self):
        # Nearly every developer's contact line carries a github link, and that
        # is not the same as claiming Git.
        assert "Git" not in self.found("someone@example.com | github.com/someone")

    def test_a_portfolio_domain_does_not_grant_what_it_spells(self):
        assert self.found("Portfolio: https://docker-notes.dev/guide") == set()

    @pytest.mark.parametrize(
        "text",
        [
            "Skills: <iframe src=javascript:alert(5)>",
            "<a href=javascript:alert(7)>Uni</a>",
            '<img src=x onerror="loadReact()">Eve',
            # No scheme to catch these: only removing the tag does it.
            '<div class="fastapi-notes">Portfolio</div>',
            '<span data-tool="PostgreSQL">ok</span>',
        ],
    )
    def test_markup_a_cv_carries_cannot_plant_a_skill(self, text):
        # A CV can hold a tag as literal text, and skills carry the largest
        # single weight in the ATS score, so a planted one would lift a
        # candidate's ranking on nothing at all.
        assert self.found(text) == set()

    @pytest.mark.parametrize("text", ["Ready to go the extra mile.", "Scored an A overall."])
    def test_names_under_three_characters_are_skipped(self, text):
        assert self.found(text) == set()

    def test_no_text_finds_nothing(self):
        assert concrete_skills_in_text(None) == []
        assert concrete_skills_in_text("") == []


class TestSummaryGrounding:
    CV = (
        "Aisha Rahman, Senior Data Engineer at Northgate Payments. "
        "Designed Python and Airflow pipelines and migrated the warehouse to Snowflake. "
        "Skills: Python, SQL, Apache Airflow, dbt, Snowflake, AWS, PostgreSQL, Docker, Terraform"
    )

    def test_a_faithful_summary_is_accepted(self):
        summary = "Eight years in data engineering, strong in Python and SQL with AWS and Snowflake."
        assert unsupported_skills_in_text(summary, self.CV) == []

    def test_generic_practice_phrases_are_not_treated_as_claims(self):
        # "data engineering" and "problem solving" are paraphrase, not tool claims.
        summary = "A senior engineer focused on data engineering, data modelling and problem solving."
        assert unsupported_skills_in_text(summary, self.CV) == []

    def test_invented_tools_are_caught(self):
        summary = "Uses Docker, Kubernetes, Jira, Tableau and Excel daily."
        found = set(unsupported_skills_in_text(summary, self.CV))
        assert {"Kubernetes", "Jira", "Tableau", "Excel"} <= found
        # Docker is genuinely on the CV and must not be flagged.
        assert "Docker" not in found

    def test_no_source_text_means_no_claim_can_be_checked(self):
        assert unsupported_skills_in_text("Uses Tableau", "") == []


class TestEducation:
    @pytest.mark.parametrize(
        "degree,level,rank",
        [
            ("B.Tech", "Bachelors", 3),
            ("Bachelor of Technology", "Bachelors", 3),
            ("B Tech in Computer Science", "Bachelors", 3),
            ("M.Sc Data Science", "Masters", 5),
            ("MBA", "MBA", 5),
            ("PhD in Physics", "Doctorate", 6),
            ("Diploma in Mechanical Engineering", "Diploma", 2),
            ("Postgraduate Diploma in Management", "Postgraduate Diploma", 4),
            ("High School", "High School", 1),
            ("Chartered Accountant", "Unknown", 0),
        ],
    )
    def test_normalises_and_ranks(self, degree, level, rank):
        got_level, _, got_rank = normalize_degree(degree)
        assert (got_level, got_rank) == (level, rank)

    def test_variants_of_one_degree_agree(self):
        variants = ["B.Tech", "B Tech", "Bachelor of Technology", "BTech"]
        results = {normalize_degree(v)[:2] for v in variants}
        assert len(results) == 1

    def test_diploma_is_not_read_as_a_masters(self):
        # "diploma in" contains the literal "ma in"; word boundaries prevent this.
        assert normalize_degree("Diploma in Mechanical")[0] == "Diploma"

    @pytest.mark.parametrize(
        "degree,explicit,expected",
        [
            ("B.Tech in Computer Science", None, "Computer Science"),
            ("MSc Data Science", None, "Data Science"),
            ("BSc", "Mathematics", "Mathematics"),
            ("MBA", None, None),
        ],
    )
    def test_specialization(self, degree, explicit, expected):
        assert extract_specialization(degree, explicit) == expected

    def test_highest_education_picks_the_top_rank(self):
        entries = [
            {"degree": "BSc", "level_rank": 3, "graduation_year": 2016},
            {"degree": "MSc", "level_rank": 5, "graduation_year": 2018},
        ]
        assert highest_education(entries)["degree"] == "MSc"

    def test_requirement_level_from_jd_text(self):
        assert parse_requirement_level("Bachelor's degree in Computer Science") == 3
        assert parse_requirement_level("Master's degree preferred") == 5
        assert parse_requirement_level("Relevant experience") == 0


class TestSeniority:
    @pytest.mark.parametrize(
        "title,level",
        [
            ("Senior Software Engineer", "Senior"),
            ("Lead Backend Engineer", "Lead"),
            ("Engineering Manager", "Manager"),
            ("Senior Engineering Manager", "Manager"),
            ("Head of Data", "Director"),
            ("Chief Technology Officer", "Executive"),
            ("Junior Developer", "Junior"),
            ("Software Engineering Intern", "Intern"),
            ("Software Engineer", None),
        ],
    )
    def test_from_title(self, title, level):
        assert seniority_from_title(title) == level

    def test_title_beats_the_experience_fallback(self):
        # Nine years does not promote someone whose title says Junior.
        assert infer_seniority("Junior Developer", 9.0) == "Junior"

    def test_experience_fallback_only_when_the_title_is_silent(self):
        assert infer_seniority("Software Engineer", 6.0) == "Senior"
        assert infer_seniority("Software Engineer", 1.0) == "Junior"
        assert infer_seniority(None, None) is None

    def test_ranks_are_ordered(self):
        assert seniority_rank("Junior") < seniority_rank("Senior") < seniority_rank("Director")


class TestValidators:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Test.User@Example.COM", "test.user@example.com"),
            ("mailto:a@b.co", "a@b.co"),
            ("a@b.co.", "a@b.co"),
            ("not an email", None),
            ("@nodomain", None),
            (None, None),
        ],
    )
    def test_email(self, raw, expected):
        assert validate_email(raw) == expected

    def test_phone_normalises_to_a_comparable_key(self):
        assert normalize_phone("+44 7700 900123") == normalize_phone("07700 900123")
        assert normalize_phone("123") is None

    def test_url_requires_the_expected_domain(self):
        assert validate_url("linkedin.com/in/someone", "linkedin") == "https://linkedin.com/in/someone"
        assert validate_url("example.com/x", "linkedin") is None

    def test_experience_mismatch_is_flagged_not_corrected(self):
        flags = check_candidate_quality(
            stated_experience=10.0, computed_experience=6.0, computed_span=6.0,
            employment_rows=[{"start_date": "2019-01", "end_date": "2025-01", "is_current": False}],
            education_rows=[{"graduation_year": 2018}],
            email="a@b.co", raw_email="a@b.co", phone="123", name="A", skills_count=5,
            undated_roles=0, gap_months=0,
        )
        codes = {f.code for f in flags}
        assert "experience_mismatch" in codes

    def test_reversed_employment_dates_are_flagged(self):
        flags = check_candidate_quality(
            stated_experience=None, computed_experience=2.0, computed_span=2.0,
            employment_rows=[{"start_date": "2022-01", "end_date": "2020-01",
                              "job_title": "Dev", "company": "X", "is_current": False}],
            education_rows=[], email="a@b.co", raw_email="a@b.co", phone=None,
            name="A", skills_count=1, undated_roles=0, gap_months=0,
        )
        assert "reversed_dates" in {f.code for f in flags}

    def test_clean_candidate_raises_no_warnings(self):
        flags = check_candidate_quality(
            stated_experience=6.0, computed_experience=6.0, computed_span=6.0,
            employment_rows=[{"start_date": "2019-01", "end_date": "2025-01", "is_current": False}],
            education_rows=[{"graduation_year": 2018}],
            email="a@b.co", raw_email="a@b.co", phone="123", name="A", skills_count=5,
            undated_roles=0, gap_months=0,
        )
        assert [f.code for f in flags if f.severity == "warning"] == []
