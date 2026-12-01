"""Professional multi-sheet Excel export (requirements 31-35).

Design decisions that matter to a recruiter opening the file:

* Real Excel tables with autofilter and frozen headers on every data sheet.
* Conditional formatting on scores, always paired with a text band ("Excellent",
  "Strong"), so the workbook is readable without relying on colour.
* Native Excel charts on the Dashboard sheet, driven by cells rather than
  images, so they stay live if the recruiter edits the data.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.core.security import neutralise_formula, safe_join_list, sanitize_filename
from backend.services.normalization.dates import format_duration

logger = get_logger(__name__)

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
TITLE_FONT = Font(bold=True, size=16, color="1F3864")
SUBTITLE_FONT = Font(italic=True, size=9, color="595959")
KPI_LABEL_FONT = Font(bold=True, size=10, color="1F3864")
KPI_VALUE_FONT = Font(bold=True, size=20, color="1F3864")
SECTION_FONT = Font(bold=True, size=12, color="1F3864")

THIN = Side(style="thin", color="D0D0D0")
CELL_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

BAND_FILLS = {
    "Excellent": PatternFill("solid", fgColor="C6EFCE"),
    "Strong": PatternFill("solid", fgColor="DDEBF7"),
    "Moderate": PatternFill("solid", fgColor="FFEB9C"),
    "Low": PatternFill("solid", fgColor="FFC7CE"),
}

def score_band(score: Optional[float]) -> str:
    if score is None:
        return "Not scored"
    if score >= 90:
        return "Excellent"
    if score >= 80:
        return "Strong"
    if score >= 70:
        return "Moderate"
    return "Low"


def _write_headers(sheet: Worksheet, headers: Sequence[str], row: int = 1) -> None:
    for index, header in enumerate(headers, start=1):
        cell = sheet.cell(row=row, column=index, value=header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = CELL_BORDER
    sheet.row_dimensions[row].height = 30


def _autosize(sheet: Worksheet, headers: Sequence[str], rows: Sequence[Sequence[Any]], cap: int = 46) -> None:
    """Width from the widest value in each column, capped so the sheet stays usable."""
    for index, header in enumerate(headers):
        widest = len(str(header))
        # Sampling the first 300 rows is enough and keeps large exports fast.
        for row in rows[:300]:
            if index < len(row) and row[index] is not None:
                widest = max(widest, min(len(str(row[index])), cap + 20))
        sheet.column_dimensions[get_column_letter(index + 1)].width = max(10, min(widest + 3, cap))


def _add_table(sheet: Worksheet, name: str, headers: Sequence[str], row_count: int) -> None:
    """Attach a real Excel table so the recruiter gets filter and sort controls."""
    if row_count <= 0:
        return
    reference = f"A1:{get_column_letter(len(headers))}{row_count + 1}"
    # Table names must be unique, alphanumeric, and cannot look like a reference.
    table = Table(displayName=name, ref=reference)
    table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium2", showRowStripes=True, showColumnStripes=False
    )
    sheet.add_table(table)


def _write_sheet(
    workbook: Workbook,
    title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    table_name: Optional[str] = None,
    freeze: str = "A2",
    wrap_columns: Sequence[int] = (),
) -> Worksheet:
    sheet = workbook.create_sheet(title=title[:31])
    _write_headers(sheet, headers)

    for row_index, row in enumerate(rows, start=2):
        for column_index, value in enumerate(row, start=1):
            cell = sheet.cell(row=row_index, column=column_index, value=neutralise_formula(value))
            cell.border = CELL_BORDER
            cell.alignment = Alignment(
                vertical="top", wrap_text=column_index in wrap_columns
            )

    _autosize(sheet, headers, rows)
    sheet.freeze_panes = freeze
    if table_name:
        _add_table(sheet, table_name, headers, len(rows))
    elif rows:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
    return sheet


# ---------------------------------------------------------------------------
# Sheet 1: Candidate Database
# ---------------------------------------------------------------------------

MAIN_HEADERS: List[str] = [
    "Candidate ID", "Candidate Name", "Email", "Phone", "Location", "LinkedIn", "Portfolio",
    "Current Job Title", "Current Company", "Total Experience", "Relevant Experience",
    "Highest Qualification", "Degree", "Specialization", "College/University", "Graduation Year",
    "Certifications", "Technical Skills", "Programming Languages", "Frameworks", "Databases",
    "Cloud Skills", "Tools", "Domain Skills", "Soft Skills", "Languages", "Previous Companies",
    "Key Achievements", "Professional Summary", "Key Strengths", "Potential Gaps",
    "ATS Score", "Score Band", "Skills Score", "Experience Score", "Seniority Score",
    "Education Score", "Industry Score", "Certification Score", "Matched Skills", "Missing Skills",
    "Recommendation", "Status", "Shortlisted", "CV Filename", "Processing Status",
]


def _skills_by_category(candidate: Dict[str, Any], category: str) -> str:
    return safe_join_list(
        [s["name"] for s in candidate["skills"] if s["category"] == category], limit=60
    )


def _main_row(candidate: Dict[str, Any]) -> List[Any]:
    score = candidate.get("score") or {}
    matched = [
        m.get("requirement")
        for m in (score.get("matched_requirements") or [])
        if m.get("type", "").endswith("skill")
    ]
    missing = [
        m.get("requirement")
        for m in (score.get("missing_requirements") or [])
        if m.get("type", "").endswith("skill")
    ]

    return [
        candidate["candidate_code"],
        candidate.get("name") or "Not Found",
        candidate.get("email") or "Not Found",
        candidate.get("phone") or "Not Found",
        candidate.get("location") or "Not Found",
        candidate.get("linkedin") or "",
        candidate.get("portfolio") or "",
        candidate.get("current_job_title") or "Not Found",
        candidate.get("current_company") or "Not Found",
        candidate.get("total_experience_years"),
        candidate.get("relevant_experience_years"),
        candidate.get("highest_qualification") or "Not Found",
        candidate.get("highest_degree") or "Not Found",
        candidate.get("highest_specialization") or "Not Found",
        candidate.get("highest_institution") or "Not Found",
        candidate.get("graduation_year"),
        safe_join_list([c["name"] for c in candidate["certifications"]]),
        _skills_by_category(candidate, "technical"),
        _skills_by_category(candidate, "programming_languages"),
        _skills_by_category(candidate, "frameworks"),
        _skills_by_category(candidate, "databases"),
        _skills_by_category(candidate, "cloud"),
        _skills_by_category(candidate, "tools"),
        _skills_by_category(candidate, "domain"),
        _skills_by_category(candidate, "soft_skills"),
        _skills_by_category(candidate, "languages"),
        safe_join_list([e["company"] for e in candidate["employment"] if e.get("company")]),
        safe_join_list(candidate.get("achievements", []), sep=" | ", limit=10),
        candidate.get("ai_summary") or candidate.get("professional_summary") or "",
        safe_join_list(candidate.get("strengths", []), sep=" | ", limit=10),
        safe_join_list(candidate.get("gaps", []), sep=" | ", limit=10),
        score.get("overall_score"),
        score_band(score.get("overall_score")),
        score.get("skills_score"),
        score.get("experience_score"),
        score.get("seniority_score"),
        score.get("education_score"),
        score.get("industry_score"),
        score.get("certification_score"),
        safe_join_list(matched),
        safe_join_list(missing),
        score.get("recommendation") or "Not scored",
        candidate.get("status") or "New",
        "Yes" if candidate.get("is_shortlisted") else "No",
        candidate.get("cv_filename") or "",
        candidate.get("processing_status") or "",
    ]


def _format_main_sheet(sheet: Worksheet, row_count: int) -> None:
    """Number formats, wrapping and conditional formatting for the main sheet."""
    if row_count <= 0:
        return
    last = row_count + 1

    score_columns = {
        "ATS Score": 32, "Skills Score": 34, "Experience Score": 35, "Seniority Score": 36,
        "Education Score": 37, "Industry Score": 38, "Certification Score": 39,
    }
    for column in score_columns.values():
        letter = get_column_letter(column)
        for row in range(2, last + 1):
            sheet.cell(row=row, column=column).number_format = "0.0"
        sheet.conditional_formatting.add(
            f"{letter}2:{letter}{last}",
            ColorScaleRule(
                start_type="num", start_value=0, start_color="F8696B",
                mid_type="num", mid_value=70, mid_color="FFEB84",
                end_type="num", end_value=100, end_color="63BE7B",
            ),
        )

    # Score band, so the workbook is not colour-dependent.
    band_letter = get_column_letter(33)
    for band, fill in BAND_FILLS.items():
        sheet.conditional_formatting.add(
            f"{band_letter}2:{band_letter}{last}",
            CellIsRule(operator="equal", formula=[f'"{band}"'], fill=fill),
        )

    recommendation_letter = get_column_letter(42)
    for label, fill in (
        ("Strong Match", BAND_FILLS["Excellent"]),
        ("Recommended", BAND_FILLS["Strong"]),
        ("Consider", BAND_FILLS["Moderate"]),
        ("Low Match", BAND_FILLS["Low"]),
    ):
        sheet.conditional_formatting.add(
            f"{recommendation_letter}2:{recommendation_letter}{last}",
            CellIsRule(operator="equal", formula=[f'"{label}"'], fill=fill),
        )

    for column in (10, 11):  # experience columns
        for row in range(2, last + 1):
            sheet.cell(row=row, column=column).number_format = "0.0"

    # Wrap the long free-text columns and give them room.
    for column in (17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 40, 41):
        letter = get_column_letter(column)
        sheet.column_dimensions[letter].width = 40
        for row in range(2, last + 1):
            sheet.cell(row=row, column=column).alignment = Alignment(wrap_text=True, vertical="top")


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

def _build_dashboard(workbook: Workbook, candidates: List[Dict[str, Any]], context: Dict[str, Any]) -> None:
    sheet = workbook.create_sheet("Dashboard", 0)
    sheet.sheet_view.showGridLines = False

    sheet["A1"] = "Candidate Screening Dashboard"
    sheet["A1"].font = TITLE_FONT
    sheet["A2"] = (
        f"Generated {datetime.now().strftime('%d %B %Y at %H:%M')}  |  "
        f"Job: {context.get('job_name') or 'No job description selected'}  |  "
        f"Scope: {context.get('scope', 'All candidates')}"
    )
    sheet["A2"].font = SUBTITLE_FONT
    sheet["A3"] = (
        "ATS scores indicate how closely each CV matches the job description. "
        "They are a job-relevance indicator, not a hiring decision."
    )
    sheet["A3"].font = SUBTITLE_FONT

    scores = [
        c["score"]["overall_score"]
        for c in candidates
        if c.get("score") and c["score"].get("overall_score") is not None
    ]
    experience = [
        c["total_experience_years"] for c in candidates if c.get("total_experience_years") is not None
    ]
    top = max(candidates, key=lambda c: (c.get("score") or {}).get("overall_score") or -1, default=None)
    top_score = (top or {}).get("score") or {}

    kpis = [
        ("Total Candidates", len(candidates)),
        ("Scored", len(scores)),
        ("Average ATS Score", round(sum(scores) / len(scores), 1) if scores else "n/a"),
        ("Highest Score", round(max(scores), 1) if scores else "n/a"),
        ("Score 90+", sum(1 for s in scores if s >= 90)),
        ("Score 80+", sum(1 for s in scores if s >= 80)),
        ("Score 70+", sum(1 for s in scores if s >= 70)),
        ("Shortlisted", sum(1 for c in candidates if c.get("is_shortlisted"))),
        ("Average Experience", f"{sum(experience) / len(experience):.1f} yrs" if experience else "n/a"),
        ("Top Candidate", (top or {}).get("name") or "n/a"),
    ]

    row = 5
    for index, (label, value) in enumerate(kpis):
        column = 1 + (index % 5) * 2
        current_row = row + (index // 5) * 3
        label_cell = sheet.cell(row=current_row, column=column, value=label)
        label_cell.font = KPI_LABEL_FONT
        value_cell = sheet.cell(row=current_row + 1, column=column, value=neutralise_formula(value))
        value_cell.font = KPI_VALUE_FONT

    # --- Distribution tables that back the charts ---------------------------
    data_row = 13
    sheet.cell(row=data_row, column=1, value="ATS Score Distribution").font = SECTION_FONT
    bands = [
        ("90-100 Excellent", sum(1 for s in scores if s >= 90)),
        ("80-89 Strong", sum(1 for s in scores if 80 <= s < 90)),
        ("70-79 Moderate", sum(1 for s in scores if 70 <= s < 80)),
        ("Below 70 Low", sum(1 for s in scores if s < 70)),
    ]
    sheet.cell(row=data_row + 1, column=1, value="Band").font = Font(bold=True)
    sheet.cell(row=data_row + 1, column=2, value="Candidates").font = Font(bold=True)
    for offset, (label, count) in enumerate(bands, start=2):
        sheet.cell(row=data_row + offset, column=1, value=label)
        sheet.cell(row=data_row + offset, column=2, value=count)

    chart = BarChart()
    chart.type = "col"
    chart.title = "ATS Score Distribution"
    chart.y_axis.title = "Candidates"
    chart.height, chart.width = 7.5, 13
    chart.add_data(
        Reference(sheet, min_col=2, min_row=data_row + 1, max_row=data_row + 1 + len(bands)),
        titles_from_data=True,
    )
    chart.set_categories(
        Reference(sheet, min_col=1, min_row=data_row + 2, max_row=data_row + 1 + len(bands))
    )
    sheet.add_chart(chart, "D13")

    # Experience ranges
    exp_row = data_row + 8
    sheet.cell(row=exp_row, column=1, value="Candidates by Experience").font = SECTION_FONT
    ranges = [
        ("0-2 yrs", lambda y: y < 2),
        ("2-5 yrs", lambda y: 2 <= y < 5),
        ("5-8 yrs", lambda y: 5 <= y < 8),
        ("8-12 yrs", lambda y: 8 <= y < 12),
        ("12+ yrs", lambda y: y >= 12),
    ]
    sheet.cell(row=exp_row + 1, column=1, value="Range").font = Font(bold=True)
    sheet.cell(row=exp_row + 1, column=2, value="Candidates").font = Font(bold=True)
    for offset, (label, predicate) in enumerate(ranges, start=2):
        sheet.cell(row=exp_row + offset, column=1, value=label)
        sheet.cell(row=exp_row + offset, column=2, value=sum(1 for y in experience if predicate(y)))

    exp_chart = BarChart()
    exp_chart.type = "col"
    exp_chart.title = "Candidates by Experience Range"
    exp_chart.height, exp_chart.width = 7.5, 13
    exp_chart.add_data(
        Reference(sheet, min_col=2, min_row=exp_row + 1, max_row=exp_row + 1 + len(ranges)),
        titles_from_data=True,
    )
    exp_chart.set_categories(
        Reference(sheet, min_col=1, min_row=exp_row + 2, max_row=exp_row + 1 + len(ranges))
    )
    sheet.add_chart(exp_chart, "D21")

    # Recommendation split
    rec_row = exp_row + 9
    sheet.cell(row=rec_row, column=1, value="Recommendation Split").font = SECTION_FONT
    recommendations: Dict[str, int] = {}
    for candidate in candidates:
        label = (candidate.get("score") or {}).get("recommendation") or "Not scored"
        recommendations[label] = recommendations.get(label, 0) + 1
    order = ["Strong Match", "Recommended", "Consider", "Low Match", "Not scored"]
    ordered = [(k, recommendations[k]) for k in order if k in recommendations]

    sheet.cell(row=rec_row + 1, column=1, value="Recommendation").font = Font(bold=True)
    sheet.cell(row=rec_row + 1, column=2, value="Candidates").font = Font(bold=True)
    for offset, (label, count) in enumerate(ordered, start=2):
        sheet.cell(row=rec_row + offset, column=1, value=label)
        sheet.cell(row=rec_row + offset, column=2, value=count)

    if ordered:
        pie = PieChart()
        pie.title = "Recommendation Split"
        pie.height, pie.width = 7.5, 12
        pie.add_data(
            Reference(sheet, min_col=2, min_row=rec_row + 1, max_row=rec_row + 1 + len(ordered)),
            titles_from_data=True,
        )
        pie.set_categories(
            Reference(sheet, min_col=1, min_row=rec_row + 2, max_row=rec_row + 1 + len(ordered))
        )
        sheet.add_chart(pie, "D30")

    # Top skills
    skill_row = rec_row + 9
    sheet.cell(row=skill_row, column=1, value="Most Common Skills").font = SECTION_FONT
    counts: Dict[str, int] = {}
    for candidate in candidates:
        for skill in candidate["skills"]:
            counts[skill["name"]] = counts.get(skill["name"], 0) + 1
    top_skills = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]

    sheet.cell(row=skill_row + 1, column=1, value="Skill").font = Font(bold=True)
    sheet.cell(row=skill_row + 1, column=2, value="Candidates").font = Font(bold=True)
    for offset, (name, count) in enumerate(top_skills, start=2):
        sheet.cell(row=skill_row + offset, column=1, value=neutralise_formula(name))
        sheet.cell(row=skill_row + offset, column=2, value=count)

    if top_skills:
        skill_chart = BarChart()
        skill_chart.type = "bar"
        skill_chart.title = "Most Common Skills"
        skill_chart.height, skill_chart.width = 10, 13
        skill_chart.add_data(
            Reference(sheet, min_col=2, min_row=skill_row + 1, max_row=skill_row + 1 + len(top_skills)),
            titles_from_data=True,
        )
        skill_chart.set_categories(
            Reference(sheet, min_col=1, min_row=skill_row + 2, max_row=skill_row + 1 + len(top_skills))
        )
        sheet.add_chart(skill_chart, "D39")

    # Top candidates table
    top_row = skill_row + 18
    sheet.cell(row=top_row, column=1, value="Top Candidates").font = SECTION_FONT
    headers = ["Rank", "Candidate", "Score", "Experience", "Recommendation"]
    for index, header in enumerate(headers, start=1):
        cell = sheet.cell(row=top_row + 1, column=index, value=header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT

    ranked = sorted(
        [c for c in candidates if (c.get("score") or {}).get("overall_score") is not None],
        key=lambda c: c["score"]["overall_score"],
        reverse=True,
    )[:10]
    for index, candidate in enumerate(ranked, start=1):
        row_index = top_row + 1 + index
        sheet.cell(row=row_index, column=1, value=index)
        sheet.cell(row=row_index, column=2, value=neutralise_formula(candidate.get("name") or candidate["candidate_code"]))
        sheet.cell(row=row_index, column=3, value=round(candidate["score"]["overall_score"], 1))
        sheet.cell(row=row_index, column=4, value=candidate.get("total_experience_years"))
        sheet.cell(row=row_index, column=5, value=candidate["score"].get("recommendation"))

    for column, width in (("A", 26), ("B", 30), ("C", 12), ("D", 14), ("E", 18)):
        sheet.column_dimensions[column].width = width


# ---------------------------------------------------------------------------
# Workbook assembly
# ---------------------------------------------------------------------------

def build_workbook(
    candidates: List[Dict[str, Any]],
    *,
    context: Optional[Dict[str, Any]] = None,
    processing_log: Optional[List[Dict[str, Any]]] = None,
) -> Workbook:
    """Assemble the full eight-sheet workbook."""
    context = context or {}
    workbook = Workbook()
    workbook.remove(workbook.active)

    _build_dashboard(workbook, candidates, context)

    # Sheet: Candidate Database
    main_rows = [_main_row(c) for c in candidates]
    main = _write_sheet(
        workbook, "Candidate Database", MAIN_HEADERS, main_rows, table_name="CandidateDatabase"
    )
    _format_main_sheet(main, len(main_rows))

    # Sheet: Candidate Skills
    skill_rows = [
        [c["candidate_code"], c.get("name") or "", s["name"], s["category"].replace("_", " ").title()]
        for c in candidates
        for s in c["skills"]
    ]
    _write_sheet(
        workbook, "Candidate Skills",
        ["Candidate ID", "Candidate Name", "Skill", "Category"],
        skill_rows, table_name="CandidateSkills",
    )

    # Sheet: Employment History
    employment_rows = [
        [
            c["candidate_code"], c.get("name") or "", e.get("company") or "Not Found",
            e.get("job_title") or "Not Found",
            e.get("start_date_raw") or e.get("start_date") or "Not stated",
            ("Present" if e.get("is_current") else (e.get("end_date_raw") or e.get("end_date") or "Not stated")),
            format_duration(e.get("duration_months")),
            e.get("duration_months"),
        ]
        for c in candidates
        for e in c["employment"]
    ]
    _write_sheet(
        workbook, "Employment History",
        ["Candidate ID", "Candidate Name", "Company", "Job Title", "Start Date", "End Date", "Duration", "Duration (months)"],
        employment_rows, table_name="EmploymentHistory",
    )

    # Sheet: Education
    education_rows = [
        [
            c["candidate_code"], c.get("name") or "", e.get("degree") or "Not Found",
            e.get("qualification_level") or "Unknown", e.get("specialization") or "Not Found",
            e.get("institution") or "Not Found", e.get("graduation_year"), e.get("grade") or "",
        ]
        for c in candidates
        for e in c["education"]
    ]
    _write_sheet(
        workbook, "Education",
        ["Candidate ID", "Candidate Name", "Degree", "Qualification Level", "Specialization", "Institution", "Graduation Year", "Grade"],
        education_rows, table_name="EducationHistory",
    )

    # Sheet: ATS Analysis
    ats_rows = []
    for candidate in candidates:
        score = candidate.get("score") or {}
        ats_rows.append(
            [
                candidate["candidate_code"], candidate.get("name") or "",
                score.get("overall_score"), score_band(score.get("overall_score")),
                score.get("skills_score"), score.get("experience_score"), score.get("seniority_score"),
                score.get("education_score"), score.get("industry_score"), score.get("certification_score"),
                safe_join_list([m.get("requirement") for m in (score.get("matched_requirements") or [])]),
                safe_join_list([m.get("requirement") for m in (score.get("missing_requirements") or [])]),
                safe_join_list(score.get("additional_strengths") or [], limit=25),
                score.get("recommendation") or "Not scored",
            ]
        )
    ats_sheet = _write_sheet(
        workbook, "ATS Analysis",
        ["Candidate ID", "Candidate Name", "Overall Score", "Score Band", "Skills Score", "Experience Score",
         "Seniority Score", "Education Score", "Industry Score", "Certification Score",
         "Matched Requirements", "Missing Requirements", "Additional Strengths", "Recommendation"],
        ats_rows, table_name="ATSAnalysis", wrap_columns=(11, 12, 13),
    )
    if ats_rows:
        last = len(ats_rows) + 1
        for column in range(3, 11):
            if column == 4:
                continue
            letter = get_column_letter(column)
            for row in range(2, last + 1):
                ats_sheet.cell(row=row, column=column).number_format = "0.0"
            ats_sheet.conditional_formatting.add(
                f"{letter}2:{letter}{last}",
                ColorScaleRule(
                    start_type="num", start_value=0, start_color="F8696B",
                    mid_type="num", mid_value=70, mid_color="FFEB84",
                    end_type="num", end_value=100, end_color="63BE7B",
                ),
            )
        band_letter = get_column_letter(4)
        for band, fill in BAND_FILLS.items():
            ats_sheet.conditional_formatting.add(
                f"{band_letter}2:{band_letter}{last}",
                CellIsRule(operator="equal", formula=[f'"{band}"'], fill=fill),
            )
        for column in (11, 12, 13):
            ats_sheet.column_dimensions[get_column_letter(column)].width = 46

    # Sheet: Certifications
    certification_rows = [
        [c["candidate_code"], c.get("name") or "", cert["name"], cert.get("issuer") or "", cert.get("year")]
        for c in candidates
        for cert in c["certifications"]
    ]
    _write_sheet(
        workbook, "Certifications",
        ["Candidate ID", "Candidate Name", "Certification", "Issuer", "Year"],
        certification_rows, table_name="CertificationsList",
    )

    # Sheet: Data Quality
    quality_rows = [
        [c["candidate_code"], c.get("name") or "", f["severity"].title(), f["code"], f["message"]]
        for c in candidates
        for f in c.get("quality_flags", [])
    ]
    _write_sheet(
        workbook, "Data Quality",
        ["Candidate ID", "Candidate Name", "Severity", "Issue", "Detail"],
        quality_rows, table_name="DataQuality", wrap_columns=(5,),
    )

    # Sheet: Processing Log
    log_rows = [
        [
            entry.get("filename"), entry.get("candidate_code") or "", entry.get("status"),
            entry.get("stage") or "", entry.get("model") or "", entry.get("extraction_version") or "",
            entry.get("attempts"), entry.get("duration_ms"),
            entry.get("started_at") or "", entry.get("completed_at") or "", entry.get("error") or "",
        ]
        for entry in (processing_log or [])
    ]
    _write_sheet(
        workbook, "Processing Log",
        ["Filename", "Candidate ID", "Status", "Stage", "Model", "Extraction Version",
         "Attempts", "Duration (ms)", "Started", "Completed", "Error"],
        log_rows, table_name="ProcessingLog", wrap_columns=(11,),
    )

    return workbook


def save_workbook(workbook: Workbook, filename: str, directory: Optional[str] = None) -> Path:
    """Write the workbook into the configured export directory."""
    export_dir = Path(directory or get_settings().storage.export_directory)
    export_dir.mkdir(parents=True, exist_ok=True)

    safe_name = sanitize_filename(filename, "Candidate_Database.xlsx")
    if not safe_name.lower().endswith(".xlsx"):
        safe_name += ".xlsx"

    path = export_dir / safe_name
    if path.exists():
        # Never silently overwrite a previous export.
        stem, suffix = path.stem, path.suffix
        path = export_dir / f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}{suffix}"

    workbook.save(path)
    logger.info("Export written: %s (%.1f KB)", path.name, path.stat().st_size / 1024)
    return path
