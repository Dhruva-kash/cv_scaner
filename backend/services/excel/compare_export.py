"""Build an Excel workbook with everything shown on the comparison dashboard."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.core.config import get_settings
from backend.core.security import neutralise_formula

# Reusable styles
_TITLE_FONT = Font(bold=True, size=14, color="1F4E79")
_SECTION_FONT = Font(bold=True, size=12, color="2E75B6")
_HEADER_FONT = Font(bold=True, size=11, color="FFFFFF")
_HEADER_FILL = PatternFill(start_color="2E75B6", end_color="2E75B6", fill_type="solid")
_BEST_FILL = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
_STRONGEST_FILL = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
_REQ_FILL = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
_PREF_FILL = PatternFill(start_color="DDEBF7", end_color="DDEBF7", fill_type="solid")
_MATCHED_FILL = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
_MISSING_FILL = PatternFill(start_color="F8D7DA", end_color="F8D7DA", fill_type="solid")
_ALT_ROW_FILL = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
_THIN_BORDER = Border(
    left=Side(style="thin", color="D9D9D9"),
    right=Side(style="thin", color="D9D9D9"),
    top=Side(style="thin", color="D9D9D9"),
    bottom=Side(style="thin", color="D9D9D9"),
)
_WRAP = Alignment(wrap_text=True, vertical="center")


def _cell(ws, *, row: int, column: int, value=None):
    """Write a cell with formula injection neutralised.

    Every value on these sheets comes from a CV, so nothing is written to this
    workbook directly - a skill such as "=cmd|' /c calc'!A1" would otherwise be
    a live formula when the recruiter opens the file.
    """
    return ws.cell(row=row, column=column, value=neutralise_formula(value))


def _style_header_row(ws, row: int, col_start: int, col_end: int) -> None:
    for c in range(col_start, col_end + 1):
        cell = ws.cell(row=row, column=c)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.border = _THIN_BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _style_data_cell(ws, row: int, col: int) -> None:
    cell = ws.cell(row=row, column=col)
    cell.border = _THIN_BORDER
    cell.alignment = _WRAP
    if row % 2 == 0:
        cell.fill = _ALT_ROW_FILL


def _write_section_title(ws, row: int, text: str) -> int:
    cell = _cell(ws, row=row, column=1, value=text)
    cell.font = _SECTION_FONT
    return row + 1


def build_compare_workbook(data: Dict[str, Any]) -> Path:
    candidates = data["candidates"]
    metrics = data["metrics"]
    codes = [c["candidate_code"] for c in candidates]
    names = [c["name"] for c in candidates]
    n_cands = len(candidates)

    wb = Workbook()

    # ── Sheet 1: Overview & Metrics ──────────────────────────────────────
    ws = wb.active
    ws.title = "Comparison Overview"
    ws.sheet_properties.tabColor = "2E75B6"

    row = 1
    _cell(ws, row=row, column=1, value="Candidate Comparison Report").font = _TITLE_FONT
    row += 1
    if data.get("job"):
        _cell(ws, row=row, column=1, value=f"Job: {data['job']['name']}").font = Font(italic=True, size=11, color="666666")
        row += 1
    if data.get("strongest"):
        s = data["strongest"]
        _cell(ws, row=row, column=1, value=f"Strongest candidate: {s['name']} (Score: {s['score']})").font = Font(bold=True, size=11, color="006100")
        ws.cell(row=row, column=1).fill = _STRONGEST_FILL
        row += 1
    row += 1

    # Candidate profile cards
    row = _write_section_title(ws, row, "Candidate Profiles")
    profile_headers = ["", "Name", "Candidate Code", "Current Title", "Company", "Location",
                       "Total Exp (yrs)", "Relevant Exp (yrs)", "Education", "Seniority",
                       "ATS Score", "Recommendation", "Status", "Shortlisted"]
    for ci, header in enumerate(profile_headers, 1):
        _cell(ws, row=row, column=ci, value=header)
    _style_header_row(ws, row, 1, len(profile_headers))
    row += 1

    for idx, c in enumerate(candidates):
        r = row + idx
        vals = [
            idx + 1,
            c["name"],
            c["candidate_code"],
            c.get("current_job_title") or "",
            c.get("current_company") or "",
            c.get("location") or "",
            c.get("total_experience_years") if c.get("total_experience_years") is not None else "",
            c.get("relevant_experience_years") if c.get("relevant_experience_years") is not None else "",
            c.get("highest_qualification") or "",
            c.get("seniority_level") or "",
            c.get("ats_score") if c.get("ats_score") is not None else "",
            c.get("recommendation") or "",
            c.get("status") or "",
            "Yes" if c.get("is_shortlisted") else "No",
        ]
        for ci, v in enumerate(vals, 1):
            _cell(ws, row=r, column=ci, value=v)
            _style_data_cell(ws, r, ci)
        if data.get("strongest") and c["candidate_code"] == data["strongest"]["candidate_code"]:
            for ci in range(1, len(vals) + 1):
                ws.cell(row=r, column=ci).fill = _STRONGEST_FILL

    row += n_cands + 2

    # Metrics table
    row = _write_section_title(ws, row, "Comparison Metrics")
    metric_headers = ["Metric"] + names
    for ci, h in enumerate(metric_headers, 1):
        _cell(ws, row=row, column=ci, value=h)
    _style_header_row(ws, row, 1, len(metric_headers))
    row += 1

    for metric in metrics:
        _cell(ws, row=row, column=1, value=metric["metric"]).font = Font(bold=True)
        _style_data_cell(ws, row, 1)
        for ci, code in enumerate(codes, 2):
            val = metric["values"].get(code, "")
            cell = _cell(ws, row=row, column=ci, value=val)
            _style_data_cell(ws, row, ci)
            if metric.get("best") == code and metric.get("higher_is_better"):
                cell.fill = _BEST_FILL
        row += 1
    row += 1

    # Certifications
    any_certs = any(c.get("certifications") for c in candidates)
    if any_certs:
        row = _write_section_title(ws, row, "Certifications")
        cert_headers = ["#"] + names
        for ci, h in enumerate(cert_headers, 1):
            _cell(ws, row=row, column=ci, value=h)
        _style_header_row(ws, row, 1, len(cert_headers))
        row += 1

        max_certs = max(len(c.get("certifications") or []) for c in candidates)
        for i in range(max_certs):
            _cell(ws, row=row, column=1, value=i + 1)
            _style_data_cell(ws, row, 1)
            for ci, c in enumerate(candidates, 2):
                certs = c.get("certifications") or []
                _cell(ws, row=row, column=ci, value=certs[i] if i < len(certs) else "")
                _style_data_cell(ws, row, ci)
            row += 1
        row += 1

    # ATS Score Components
    any_components = any(c.get("components") for c in candidates)
    if any_components:
        row = _write_section_title(ws, row, "ATS Score Breakdown")
        comp_headers = ["Component"] + names
        for ci, h in enumerate(comp_headers, 1):
            _cell(ws, row=row, column=ci, value=h)
        _style_header_row(ws, row, 1, len(comp_headers))
        row += 1

        component_keys = ["skills", "experience", "seniority", "education", "industry", "certifications"]
        component_labels = ["Skills Match", "Experience", "Seniority", "Education", "Industry", "Certifications"]
        for key, label in zip(component_keys, component_labels):
            _cell(ws, row=row, column=1, value=label).font = Font(bold=True)
            _style_data_cell(ws, row, 1)
            vals_list = []
            for ci, c in enumerate(candidates, 2):
                v = (c.get("components") or {}).get(key)
                display = f"{v}%" if v is not None else ""
                _cell(ws, row=row, column=ci, value=display)
                _style_data_cell(ws, row, ci)
                if v is not None:
                    vals_list.append((ci, v))
            if vals_list:
                best_ci = max(vals_list, key=lambda x: x[1])[0]
                ws.cell(row=row, column=best_ci).fill = _BEST_FILL
            row += 1
        row += 1

    # Auto-fit columns
    for ci in range(1, len(metric_headers) + 2):
        ws.column_dimensions[get_column_letter(ci)].width = 22
    ws.column_dimensions["A"].width = 28

    # ── Sheet 2: Requirement Matrix ──────────────────────────────────────
    matrix = data.get("requirement_matrix") or []
    if matrix:
        ws2 = wb.create_sheet("Requirement Matrix")
        ws2.sheet_properties.tabColor = "ED7D31"

        r = 1
        _cell(ws2, row=r, column=1, value="Requirement-by-Requirement Matrix").font = _TITLE_FONT
        if data.get("job"):
            _cell(ws2, row=r, column=3, value=f"Job: {data['job']['name']}").font = Font(italic=True, color="666666")
        r += 2

        req_headers = ["Requirement", "Kind"] + names + ["Coverage"]
        for ci, h in enumerate(req_headers, 1):
            _cell(ws2, row=r, column=ci, value=h)
        _style_header_row(ws2, r, 1, len(req_headers))
        r += 1

        for req_row in matrix:
            _cell(ws2, row=r, column=1, value=req_row["requirement"])
            _style_data_cell(ws2, r, 1)

            kind_cell = _cell(ws2, row=r, column=2, value=req_row["kind"])
            kind_cell.fill = _REQ_FILL if req_row["kind"] == "Required" else _PREF_FILL
            kind_cell.border = _THIN_BORDER

            matched_count = 0
            for ci, code in enumerate(codes, 3):
                hit = req_row["candidates"].get(code) or ""
                cell = _cell(ws2, row=r, column=ci, value=hit or "Not evidenced")
                _style_data_cell(ws2, r, ci)
                if hit:
                    cell.fill = _MATCHED_FILL
                    matched_count += 1
                else:
                    cell.fill = _MISSING_FILL
                    cell.font = Font(italic=True, color="999999")

            coverage = f"{matched_count}/{n_cands}"
            _cell(ws2, row=r, column=len(req_headers), value=coverage)
            _style_data_cell(ws2, r, len(req_headers))
            r += 1

        # Summary row
        r += 1
        _cell(ws2, row=r, column=1, value="Total Matched Requirements").font = Font(bold=True)
        for ci, c in enumerate(candidates, 3):
            matched = len(c.get("matched_requirements") or [])
            total_reqs = len(matrix)
            _cell(ws2, row=r, column=ci, value=f"{matched}/{total_reqs}")
            _style_data_cell(ws2, r, ci)

        for ci in range(1, len(req_headers) + 1):
            ws2.column_dimensions[get_column_letter(ci)].width = 22
        ws2.column_dimensions["A"].width = 30
        ws2.column_dimensions["B"].width = 12

    # ── Sheet 3: Skills Analysis ─────────────────────────────────────────
    ws3 = wb.create_sheet("Skills Analysis")
    ws3.sheet_properties.tabColor = "70AD47"

    r = 1
    _cell(ws3, row=r, column=1, value="Skills Analysis").font = _TITLE_FONT
    r += 2

    # Common skills
    common = data.get("common_skills") or []
    r = _write_section_title(ws3, r, f"Skills in Common ({len(common)})")
    if common:
        for ci, h in enumerate(["#", "Skill"], 1):
            _cell(ws3, row=r, column=ci, value=h)
        _style_header_row(ws3, r, 1, 2)
        r += 1
        for i, skill in enumerate(common, 1):
            _cell(ws3, row=r, column=1, value=i)
            _cell(ws3, row=r, column=2, value=skill)
            _style_data_cell(ws3, r, 1)
            _style_data_cell(ws3, r, 2)
            r += 1
    else:
        _cell(ws3, row=r, column=1, value="No skills are shared by all candidates.").font = Font(italic=True, color="999999")
        r += 1
    r += 1

    # Unique skills per candidate
    unique = data.get("unique_skills") or {}
    r = _write_section_title(ws3, r, "Unique Skills per Candidate")
    for c in candidates:
        code = c["candidate_code"]
        skills = unique.get(code) or []
        _cell(ws3, row=r, column=1, value=c["name"]).font = Font(bold=True, size=11)
        _cell(ws3, row=r, column=2, value=f"{len(skills)} unique skill(s)").font = Font(italic=True, color="666666")
        r += 1
        if skills:
            for ci, h in enumerate(["#", "Skill"], 1):
                _cell(ws3, row=r, column=ci, value=h)
            _style_header_row(ws3, r, 1, 2)
            r += 1
            for i, skill in enumerate(skills, 1):
                _cell(ws3, row=r, column=1, value=i)
                _cell(ws3, row=r, column=2, value=skill)
                _style_data_cell(ws3, r, 1)
                _style_data_cell(ws3, r, 2)
                r += 1
        else:
            _cell(ws3, row=r, column=1, value="Nothing unique to this candidate.").font = Font(italic=True, color="999999")
            r += 1
        r += 1

    ws3.column_dimensions["A"].width = 10
    ws3.column_dimensions["B"].width = 40

    # ── Sheet 4: Strengths & Gaps ────────────────────────────────────────
    ws4 = wb.create_sheet("Strengths & Gaps")
    ws4.sheet_properties.tabColor = "FFC000"

    r = 1
    _cell(ws4, row=r, column=1, value="Strengths & Gaps").font = _TITLE_FONT
    r += 2

    for c in candidates:
        _cell(ws4, row=r, column=1, value=c["name"]).font = Font(bold=True, size=12, color="1F4E79")
        _cell(ws4, row=r, column=2, value=c["candidate_code"]).font = Font(italic=True, color="999999")
        if c.get("ats_score") is not None:
            _cell(ws4, row=r, column=3, value=f"ATS Score: {c['ats_score']}").font = Font(bold=True)
        r += 1

        # Strengths
        strengths = c.get("strengths") or []
        _cell(ws4, row=r, column=1, value="Strengths").font = _SECTION_FONT
        r += 1
        if strengths:
            for s in strengths:
                _cell(ws4, row=r, column=1, value=f"  • {s}")
                _style_data_cell(ws4, r, 1)
                r += 1
        else:
            _cell(ws4, row=r, column=1, value="  None recorded.").font = Font(italic=True, color="999999")
            r += 1

        # Missing requirements / gaps
        missing = c.get("missing_requirements") or []
        gaps = c.get("gaps") or []
        all_gaps = list(dict.fromkeys(missing + gaps))
        _cell(ws4, row=r, column=1, value="Not Evidenced / Gaps").font = _SECTION_FONT
        r += 1
        if all_gaps:
            for g in all_gaps:
                cell = _cell(ws4, row=r, column=1, value=f"  • {g}")
                cell.font = Font(color="CC0000")
                _style_data_cell(ws4, r, 1)
                r += 1
        else:
            _cell(ws4, row=r, column=1, value="  Nothing missing.").font = Font(italic=True, color="999999")
            r += 1

        # Matched requirements
        matched = c.get("matched_requirements") or []
        if matched:
            _cell(ws4, row=r, column=1, value="Matched Requirements").font = _SECTION_FONT
            r += 1
            for m in matched:
                cell = _cell(ws4, row=r, column=1, value=f"  ✓ {m}")
                cell.font = Font(color="006100")
                _style_data_cell(ws4, r, 1)
                r += 1

        # Industries
        industries = c.get("industries") or []
        if industries:
            _cell(ws4, row=r, column=1, value="Industries").font = _SECTION_FONT
            r += 1
            _cell(ws4, row=r, column=1, value=", ".join(industries))
            r += 1

        r += 2

    ws4.column_dimensions["A"].width = 50
    ws4.column_dimensions["B"].width = 18
    ws4.column_dimensions["C"].width = 18

    # ── Final touches ────────────────────────────────────────────────────
    # Note at the bottom of overview
    _cell(ws, row=ws.max_row + 2, column=1, value=data.get("note", "")).font = Font(italic=True, size=9, color="999999")

    export_dir = Path(get_settings().storage.export_directory)
    export_dir.mkdir(parents=True, exist_ok=True)
    path = export_dir / "Comparison_Export.xlsx"
    wb.save(str(path))
    return path
