"""Build an Excel workbook with everything shown on the comparison dashboard."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from backend.core.config import get_settings
from backend.services.excel.styles import (
    ABSENT_FONT,
    BEST_FILL,
    CELL_BORDER,
    GAP_FONT,
    HIGHLIGHT_FONT,
    LABEL_FONT,
    MATCHED_FILL,
    MET_FONT,
    MISSING_FILL,
    NAME_FONT,
    NOTE_FONT,
    FOOTNOTE_FONT,
    PREFERRED_FILL,
    REQUIRED_FILL,
    SECTION_FONT,
    STRONGEST_FILL,
    SUBHEADING_FONT,
    TAB_GAPS,
    TAB_MATRIX,
    TAB_PRIMARY,
    TAB_SKILLS,
    TITLE_FONT,
    safe_cell,
    section_title,
    style_data_cell,
    style_header_row,
)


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
    ws.sheet_properties.tabColor = TAB_PRIMARY

    row = 1
    safe_cell(ws, row=row, column=1, value="Candidate Comparison Report").font = TITLE_FONT
    row += 1
    if data.get("job"):
        safe_cell(ws, row=row, column=1, value=f"Job: {data['job']['name']}").font = NOTE_FONT
        row += 1
    if data.get("strongest"):
        s = data["strongest"]
        safe_cell(ws, row=row, column=1, value=f"Strongest candidate: {s['name']} (Score: {s['score']})").font = HIGHLIGHT_FONT
        ws.cell(row=row, column=1).fill = STRONGEST_FILL
        row += 1
    row += 1

    # Candidate profile cards
    row = section_title(ws, row, "Candidate Profiles")
    profile_headers = ["", "Name", "Candidate Code", "Current Title", "Company", "Location",
                       "Total Exp (yrs)", "Relevant Exp (yrs)", "Education", "Seniority",
                       "ATS Score", "Recommendation", "Status", "Shortlisted"]
    for ci, header in enumerate(profile_headers, 1):
        safe_cell(ws, row=row, column=ci, value=header)
    style_header_row(ws, row, 1, len(profile_headers))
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
            safe_cell(ws, row=r, column=ci, value=v)
            style_data_cell(ws, r, ci)
        if data.get("strongest") and c["candidate_code"] == data["strongest"]["candidate_code"]:
            for ci in range(1, len(vals) + 1):
                ws.cell(row=r, column=ci).fill = STRONGEST_FILL

    row += n_cands + 2

    # Metrics table
    row = section_title(ws, row, "Comparison Metrics")
    metric_headers = ["Metric"] + names
    for ci, h in enumerate(metric_headers, 1):
        safe_cell(ws, row=row, column=ci, value=h)
    style_header_row(ws, row, 1, len(metric_headers))
    row += 1

    for metric in metrics:
        safe_cell(ws, row=row, column=1, value=metric["metric"]).font = LABEL_FONT
        style_data_cell(ws, row, 1)
        for ci, code in enumerate(codes, 2):
            val = metric["values"].get(code, "")
            cell = safe_cell(ws, row=row, column=ci, value=val)
            style_data_cell(ws, row, ci)
            if metric.get("best") == code and metric.get("higher_is_better"):
                cell.fill = BEST_FILL
        row += 1
    row += 1

    # Certifications
    any_certs = any(c.get("certifications") for c in candidates)
    if any_certs:
        row = section_title(ws, row, "Certifications")
        cert_headers = ["#"] + names
        for ci, h in enumerate(cert_headers, 1):
            safe_cell(ws, row=row, column=ci, value=h)
        style_header_row(ws, row, 1, len(cert_headers))
        row += 1

        max_certs = max(len(c.get("certifications") or []) for c in candidates)
        for i in range(max_certs):
            safe_cell(ws, row=row, column=1, value=i + 1)
            style_data_cell(ws, row, 1)
            for ci, c in enumerate(candidates, 2):
                certs = c.get("certifications") or []
                safe_cell(ws, row=row, column=ci, value=certs[i] if i < len(certs) else "")
                style_data_cell(ws, row, ci)
            row += 1
        row += 1

    # ATS Score Components
    any_components = any(c.get("components") for c in candidates)
    if any_components:
        row = section_title(ws, row, "ATS Score Breakdown")
        comp_headers = ["Component"] + names
        for ci, h in enumerate(comp_headers, 1):
            safe_cell(ws, row=row, column=ci, value=h)
        style_header_row(ws, row, 1, len(comp_headers))
        row += 1

        component_keys = ["skills", "experience", "seniority", "education", "industry", "certifications"]
        component_labels = ["Skills Match", "Experience", "Seniority", "Education", "Industry", "Certifications"]
        for key, label in zip(component_keys, component_labels):
            safe_cell(ws, row=row, column=1, value=label).font = LABEL_FONT
            style_data_cell(ws, row, 1)
            vals_list = []
            for ci, c in enumerate(candidates, 2):
                v = (c.get("components") or {}).get(key)
                display = f"{v}%" if v is not None else ""
                safe_cell(ws, row=row, column=ci, value=display)
                style_data_cell(ws, row, ci)
                if v is not None:
                    vals_list.append((ci, v))
            if vals_list:
                best_ci = max(vals_list, key=lambda x: x[1])[0]
                ws.cell(row=row, column=best_ci).fill = BEST_FILL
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
        ws2.sheet_properties.tabColor = TAB_MATRIX

        r = 1
        safe_cell(ws2, row=r, column=1, value="Requirement-by-Requirement Matrix").font = TITLE_FONT
        if data.get("job"):
            safe_cell(ws2, row=r, column=3, value=f"Job: {data['job']['name']}").font = NOTE_FONT
        r += 2

        req_headers = ["Requirement", "Kind"] + names + ["Coverage"]
        for ci, h in enumerate(req_headers, 1):
            safe_cell(ws2, row=r, column=ci, value=h)
        style_header_row(ws2, r, 1, len(req_headers))
        r += 1

        for req_row in matrix:
            safe_cell(ws2, row=r, column=1, value=req_row["requirement"])
            style_data_cell(ws2, r, 1)

            kind_cell = safe_cell(ws2, row=r, column=2, value=req_row["kind"])
            kind_cell.fill = REQUIRED_FILL if req_row["kind"] == "Required" else PREFERRED_FILL
            kind_cell.border = CELL_BORDER

            matched_count = 0
            for ci, code in enumerate(codes, 3):
                hit = req_row["candidates"].get(code) or ""
                cell = safe_cell(ws2, row=r, column=ci, value=hit or "Not evidenced")
                style_data_cell(ws2, r, ci)
                if hit:
                    cell.fill = MATCHED_FILL
                    matched_count += 1
                else:
                    cell.fill = MISSING_FILL
                    cell.font = ABSENT_FONT

            coverage = f"{matched_count}/{n_cands}"
            safe_cell(ws2, row=r, column=len(req_headers), value=coverage)
            style_data_cell(ws2, r, len(req_headers))
            r += 1

        # Summary row
        r += 1
        safe_cell(ws2, row=r, column=1, value="Total Matched Requirements").font = LABEL_FONT
        for ci, c in enumerate(candidates, 3):
            matched = len(c.get("matched_requirements") or [])
            total_reqs = len(matrix)
            safe_cell(ws2, row=r, column=ci, value=f"{matched}/{total_reqs}")
            style_data_cell(ws2, r, ci)

        for ci in range(1, len(req_headers) + 1):
            ws2.column_dimensions[get_column_letter(ci)].width = 22
        ws2.column_dimensions["A"].width = 30
        ws2.column_dimensions["B"].width = 12

    # ── Sheet 3: Skills Analysis ─────────────────────────────────────────
    ws3 = wb.create_sheet("Skills Analysis")
    ws3.sheet_properties.tabColor = TAB_SKILLS

    r = 1
    safe_cell(ws3, row=r, column=1, value="Skills Analysis").font = TITLE_FONT
    r += 2

    # Common skills
    common = data.get("common_skills") or []
    r = section_title(ws3, r, f"Skills in Common ({len(common)})")
    if common:
        for ci, h in enumerate(["#", "Skill"], 1):
            safe_cell(ws3, row=r, column=ci, value=h)
        style_header_row(ws3, r, 1, 2)
        r += 1
        for i, skill in enumerate(common, 1):
            safe_cell(ws3, row=r, column=1, value=i)
            safe_cell(ws3, row=r, column=2, value=skill)
            style_data_cell(ws3, r, 1)
            style_data_cell(ws3, r, 2)
            r += 1
    else:
        safe_cell(ws3, row=r, column=1, value="No skills are shared by all candidates.").font = ABSENT_FONT
        r += 1
    r += 1

    # Unique skills per candidate
    unique = data.get("unique_skills") or {}
    r = section_title(ws3, r, "Unique Skills per Candidate")
    for c in candidates:
        code = c["candidate_code"]
        skills = unique.get(code) or []
        safe_cell(ws3, row=r, column=1, value=c["name"]).font = SUBHEADING_FONT
        safe_cell(ws3, row=r, column=2, value=f"{len(skills)} unique skill(s)").font = NOTE_FONT
        r += 1
        if skills:
            for ci, h in enumerate(["#", "Skill"], 1):
                safe_cell(ws3, row=r, column=ci, value=h)
            style_header_row(ws3, r, 1, 2)
            r += 1
            for i, skill in enumerate(skills, 1):
                safe_cell(ws3, row=r, column=1, value=i)
                safe_cell(ws3, row=r, column=2, value=skill)
                style_data_cell(ws3, r, 1)
                style_data_cell(ws3, r, 2)
                r += 1
        else:
            safe_cell(ws3, row=r, column=1, value="Nothing unique to this candidate.").font = ABSENT_FONT
            r += 1
        r += 1

    ws3.column_dimensions["A"].width = 10
    ws3.column_dimensions["B"].width = 40

    # ── Sheet 4: Strengths & Gaps ────────────────────────────────────────
    ws4 = wb.create_sheet("Strengths & Gaps")
    ws4.sheet_properties.tabColor = TAB_GAPS

    r = 1
    safe_cell(ws4, row=r, column=1, value="Strengths & Gaps").font = TITLE_FONT
    r += 2

    for c in candidates:
        safe_cell(ws4, row=r, column=1, value=c["name"]).font = NAME_FONT
        safe_cell(ws4, row=r, column=2, value=c["candidate_code"]).font = ABSENT_FONT
        if c.get("ats_score") is not None:
            safe_cell(ws4, row=r, column=3, value=f"ATS Score: {c['ats_score']}").font = LABEL_FONT
        r += 1

        # Strengths
        strengths = c.get("strengths") or []
        safe_cell(ws4, row=r, column=1, value="Strengths").font = SECTION_FONT
        r += 1
        if strengths:
            for s in strengths:
                safe_cell(ws4, row=r, column=1, value=f"  • {s}")
                style_data_cell(ws4, r, 1)
                r += 1
        else:
            safe_cell(ws4, row=r, column=1, value="  None recorded.").font = ABSENT_FONT
            r += 1

        # Missing requirements / gaps
        missing = c.get("missing_requirements") or []
        gaps = c.get("gaps") or []
        all_gaps = list(dict.fromkeys(missing + gaps))
        safe_cell(ws4, row=r, column=1, value="Not Evidenced / Gaps").font = SECTION_FONT
        r += 1
        if all_gaps:
            for g in all_gaps:
                cell = safe_cell(ws4, row=r, column=1, value=f"  • {g}")
                cell.font = GAP_FONT
                style_data_cell(ws4, r, 1)
                r += 1
        else:
            safe_cell(ws4, row=r, column=1, value="  Nothing missing.").font = ABSENT_FONT
            r += 1

        # Matched requirements
        matched = c.get("matched_requirements") or []
        if matched:
            safe_cell(ws4, row=r, column=1, value="Matched Requirements").font = SECTION_FONT
            r += 1
            for m in matched:
                cell = safe_cell(ws4, row=r, column=1, value=f"  ✓ {m}")
                cell.font = MET_FONT
                style_data_cell(ws4, r, 1)
                r += 1

        # Industries
        industries = c.get("industries") or []
        if industries:
            safe_cell(ws4, row=r, column=1, value="Industries").font = SECTION_FONT
            r += 1
            safe_cell(ws4, row=r, column=1, value=", ".join(industries))
            r += 1

        r += 2

    ws4.column_dimensions["A"].width = 50
    ws4.column_dimensions["B"].width = 18
    ws4.column_dimensions["C"].width = 18

    # ── Final touches ────────────────────────────────────────────────────
    # Note at the bottom of overview
    safe_cell(ws, row=ws.max_row + 2, column=1, value=data.get("note", "")).font = FOOTNOTE_FONT

    export_dir = Path(get_settings().storage.export_directory)
    export_dir.mkdir(parents=True, exist_ok=True)
    path = export_dir / "Comparison_Export.xlsx"
    wb.save(str(path))
    return path
