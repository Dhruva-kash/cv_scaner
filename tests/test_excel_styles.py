"""The two workbooks must keep using one styling stack.

They did not. ``builder.py`` declared a palette for the candidate database and
``compare_export.py`` declared another for the comparison report, and the two
had drifted: three blues for a heading, two greys for the same border, and a
green that meant "excellent" in one file and "matched" in the other. Both were
internally consistent, which is why nobody noticed - the disagreement is only
visible when a recruiter opens both downloads on the same afternoon.

So the first tests here are a tripwire rather than a behaviour check: a Font, a
PatternFill, a Border or a bare colour declared anywhere but styles.py is how
the second stack would come back.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from openpyxl import load_workbook

from backend.models.entities import Candidate
from backend.services.excel import styles
from backend.services.excel.compare_export import build_compare_workbook
from backend.services.excel.export_service import export_candidates
from backend.services.extraction.pipeline import process_cv_file
from backend.services.matching.candidate_service import compare_candidates
from tests.conftest import minimal_extraction

EXCEL_DIR = Path(__file__).resolve().parents[1] / "backend" / "services" / "excel"

# openpyxl's style constructors. Alignment is left out: builder.py builds one
# per column, out of whether that column wraps, so it cannot be a constant.
STYLE_CLASSES = {"Font", "PatternFill", "Border", "Side", "ColorScaleRule"}
COLOUR = re.compile(r"""["']#?[0-9A-Fa-f]{6}["']""")

CV_TEXT = """{name}
{name_slug}@example.com | +47 400 00 000 | Oslo, Norway

PROFESSIONAL SUMMARY
An engineer with several years of experience building and running backend
services for employers across the Nordic region.

EXPERIENCE
Senior Engineer, Northwind Systems
January 2020 - Present
- Built and ran the backend services behind the ordering system.

EDUCATION
BSc Computer Science, University of Oslo, 2016 - 2020

SKILLS
Python, PostgreSQL
"""


def _modules():
    return sorted(p for p in EXCEL_DIR.glob("*.py") if p.name != "styles.py")


@pytest.fixture
def two_candidates(db, fake_provider, monkeypatch, tmp_path):
    """Enough of a database to build both workbooks from."""
    monkeypatch.setattr(
        "backend.services.extraction.pipeline.generate_summary_from_extraction",
        lambda extraction, text=None: None,
    )
    for name, slug in (("Ada Lovelace", "ada"), ("Grace Hopper", "grace")):
        path = tmp_path / f"{slug}.txt"
        path.write_text(CV_TEXT.format(name=name, name_slug=slug), encoding="utf-8")
        payload = minimal_extraction()
        payload["candidate"].update(name=name, email=f"{slug}@example.com")
        fake_provider.install(json.dumps(payload))
        outcome = process_cv_file(db, path)
        assert outcome.status == "success", outcome.error
    db.commit()
    return db


class TestOneStylingStack:
    def test_no_module_but_styles_builds_a_style_of_its_own(self):
        offenders = []
        for path in _modules():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in STYLE_CLASSES
                ):
                    offenders.append(f"{path.name}:{node.lineno}: {node.func.id}(...)")

        assert offenders == [], (
            "a style built outside styles.py is how the two stacks came apart; "
            "name it there and import it:\n  " + "\n  ".join(offenders)
        )

    def test_no_module_but_styles_names_a_colour(self):
        offenders = []
        for path in _modules():
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if COLOUR.search(line):
                    offenders.append(f"{path.name}:{number}: {line.strip()}")

        assert offenders == [], (
            "a colour written outside styles.py cannot be changed in one place:\n  "
            + "\n  ".join(offenders)
        )

    def test_the_tripwire_recognises_both(self):
        # Otherwise a change here could quietly stop checking.
        tree = ast.parse('x = Font(bold=True)\ny = "1F3864"\n')
        calls = [
            node.func.id for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        ]
        assert calls == ["Font"] and "Font" in STYLE_CLASSES
        assert COLOUR.search('fgColor="1F3864"')
        assert not COLOUR.search("width = 22")


class TestTheWorkbooksAgree:
    """Both files a recruiter downloads read as the same product."""

    def test_the_two_header_rows_are_the_same_blue(self, two_candidates):
        exported = export_candidates(two_candidates, scope="all")
        two_candidates.commit()
        ids = [candidate.id for candidate in two_candidates.query(Candidate).all()]
        comparison = build_compare_workbook(compare_candidates(two_candidates, ids))

        database_sheet = load_workbook(exported["path"])["Candidate Database"]
        overview = load_workbook(comparison)["Comparison Overview"]

        main_header = database_sheet.cell(row=1, column=1).fill.fgColor.rgb
        compare_header = next(
            cell.fill.fgColor.rgb
            for row in overview.iter_rows()
            for cell in row
            if cell.value == "Candidate Code"
        )

        assert main_header.endswith(styles.INK), main_header
        assert compare_header == main_header, compare_header

    def test_met_and_unmet_stay_different_colours(self):
        """Merging the palette must not collapse two meanings into one shade."""
        assert styles.MATCHED_FILL.fgColor.rgb != styles.MISSING_FILL.fgColor.rgb
        assert styles.REQUIRED_FILL.fgColor.rgb != styles.PREFERRED_FILL.fgColor.rgb
        bands = {fill.fgColor.rgb for fill in styles.BAND_FILLS.values()}
        assert len(bands) == len(styles.BAND_FILLS)

    def test_a_score_scale_is_a_fresh_rule_each_time(self):
        """One rule object shared by two sheets is a bug openpyxl will not warn about."""
        assert styles.score_colour_scale() is not styles.score_colour_scale()
