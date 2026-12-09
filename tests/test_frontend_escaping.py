"""The page had no tests of any kind, so nothing held its escaping contract.

The frontend is plain scripts sharing one global scope, with no build step, and
every function that renders a candidate's details is a string builder. So they
can be driven directly: the harness evaluates the real files in a Node vm
context, exactly as the browser evaluates them, calls each renderer with the
payloads a candidate could put on their own CV, and hands back the HTML. These
tests then read it.

Two sinks turned up the first time it ran: meter() wrote its label unescaped,
and a candidate's own URL reached href through esc() alone, which keeps the
attribute well formed but says nothing about "javascript:".
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
HARNESS = Path(__file__).resolve().parent / "frontend_harness.mjs"
JS_DIR = BASE_DIR / "frontend" / "js"

# A tag the browser could open. Only the "<" matters: "onerror=alert(1)" is
# part of the payload's text and survives escaping as text, which is the point -
# "&lt;img src=x onerror=alert(1)&gt;" is exactly what the recruiter should see.
# The renderers write their own tags (a chart is SVG), so the payloads are
# looked for as they were written, not tag names in the abstract.
FORBIDDEN = (
    "<img src=x",
    "<script>",
    "</td></tr>",
    '" onmouseover="',
)


@pytest.fixture(scope="module")
def rendered() -> dict:
    """Every case the harness renders, as {name: html}."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed; the frontend harness needs it")
    result = subprocess.run(
        [node, str(HARNESS), str(JS_DIR)],
        capture_output=True, text=True, timeout=120, cwd=str(BASE_DIR),
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    broken = {name: html for name, html in output.items() if html.startswith("HARNESS ERROR")}
    assert not broken, broken
    return output


def test_the_harness_drove_every_renderer(rendered):
    """A renderer that stopped being called would make the rest meaningless."""
    assert len(rendered) >= 20
    # esc(null) is "" on purpose; everything else must have produced something.
    for name, html in rendered.items():
        if name != "esc_null":
            assert html != "", name


def test_the_page_loads_every_script_there_is():
    """A view in its own file is only a view if the page asks for it.

    The views were one 77 KB file and are now one file each, so there is a new
    way to get this wrong: write the file, forget the script tag, and the
    functions it declares are simply not there when the tab is opened. Nothing
    fails at startup - the tab just throws when somebody clicks it.
    """
    page = (BASE_DIR / "frontend" / "index.html").read_text(encoding="utf-8")
    loaded = set(re.findall(r'src="/static/js/([\w.-]+\.js)', page))
    on_disk = {path.name for path in JS_DIR.glob("*.js")}

    assert on_disk - loaded == set(), "on disk but never loaded by the page"
    assert loaded - on_disk == set(), "loaded by the page but not on disk"


class TestNoRendererEmitsMarkup:
    """Each case is one renderer fed a hostile name, label, skill or degree."""

    @pytest.mark.parametrize("case", [
        "esc", "bar_chart", "column_chart", "donut_chart", "no_data", "gauge",
        "skills_card", "contact_cell", "education_cell", "recommendation_pill",
        "kpi_card", "kpi_card_linked", "empty_state", "meter",
    ])
    def test_the_payload_comes_out_as_text(self, rendered, case):
        html = rendered[case]
        for marker in FORBIDDEN:
            assert marker not in html, f"{case} emitted {marker!r}: {html[:200]}"
        # Belt and braces: no tag may be opened whose name the payload supplied.
        for tag in ("<img", "<iframe", "<script"):
            assert tag not in html, f"{case} opened {tag}: {html[:200]}"

    def test_the_payload_is_present_escaped_rather_than_dropped(self, rendered):
        """Escaped, not silently removed: the recruiter must still see the text."""
        assert "&lt;img src=x onerror=alert(1)&gt;" in rendered["esc"]
        assert "&lt;img src=x onerror=alert(1)&gt;" in rendered["skills_card"]

    def test_quotes_cannot_break_out_of_an_attribute(self, rendered):
        assert rendered["esc_quotes"] == "&quot; &#39; &amp; &lt; &gt;"
        # The skill's proficiency went into a title attribute.
        assert '" onmouseover="' not in rendered["skills_card"]

    def test_nothing_is_rendered_for_a_missing_value(self, rendered):
        assert rendered["esc_null"] == ""


class TestALinkTheCandidateSupplied:
    """esc() keeps an href well formed but says nothing about its scheme, and
    "javascript:alert(1)" holds no character for esc() to touch."""

    @pytest.mark.parametrize("case", [
        "safe_url_javascript", "safe_url_data", "safe_url_vbscript",
        "safe_url_mixed_case", "safe_url_leading_space",
    ])
    def test_an_executable_scheme_is_refused(self, rendered, case):
        assert rendered[case] == "#", rendered[case]

    def test_an_ordinary_profile_link_is_kept(self, rendered):
        assert rendered["safe_url_https"] == "https://www.linkedin.com/in/someone"

    def test_one_of_our_own_paths_is_kept(self, rendered):
        assert rendered["safe_url_own_path"] == "/api/exports/download/report.xlsx"

    def test_the_candidate_table_uses_the_guard(self, rendered):
        """The scheme may still appear in the title, which is text the recruiter
        reads; what matters is that no href points at it."""
        assert 'href="javascript:' not in rendered["contact_cell"]
        assert 'href="#"' in rendered["contact_cell"]


class TestTheRenderersStillWork:
    """The guards must not have broken ordinary output."""

    def test_a_score_badge_reads_normally(self, rendered):
        assert rendered["score_badge"] == '<span class="badge-score excellent">91.0</span>'

    def test_a_meter_without_a_label_shows_its_number(self, rendered):
        assert "50%" in rendered["meter_no_label"]

    def test_a_chart_still_carries_its_count(self, rendered):
        assert ">3</text>" in rendered["bar_chart"]

    def test_a_real_skill_beside_a_hostile_one_is_shown(self, rendered):
        assert "Norwegian" in rendered["skills_card"]


def test_every_render_site_in_the_source_escapes_or_formats():
    """A tripwire over the source itself, for a renderer the harness misses.

    Only numbers are interpolated bare today - counts, ids, percentages - so a
    new bare interpolation of a text field shows up here as a new entry. It is
    a prompt to wrap the value, not a proof of a defect.
    """
    import re

    literal = re.compile(r"`(?:[^`\\]|\\.)*`", re.S)

    def interpolations(text: str):
        out, index = [], 0
        while True:
            start = text.find("${", index)
            if start == -1:
                return out
            depth, position = 1, start + 2
            while position < len(text) and depth:
                if text[position] == "{":
                    depth += 1
                elif text[position] == "}":
                    depth -= 1
                position += 1
            out.append(text[start + 2: position - 1])
            index = position

    # Property names whose value is a number or an internal enum, never CV text.
    NUMERIC = re.compile(
        r"\.(id|job_id|count|percent|processed|remaining|successful|total|page|pages|"
        r"rank|length|size_kb|year|polls|files_queued_total|skill_count|candidates|"
        r"sheets|temperature|timeout_seconds|max_retries|max_input_chars|concurrency|"
        r"max_output_tokens|context_length|retry_count|max_file_mb|retention_days|"
        r"duplicate_similarity_threshold|preferred_skill_credit|consider|recommended|"
        r"strong_match|required_skills|preferred_skills|jobs|icon)$"
    )

    bare = set()
    for path in sorted(JS_DIR.glob("*.js")):
        for block in literal.findall(path.read_text(encoding="utf-8")):
            if "<" not in block:
                continue
            for expression in interpolations(block):
                flat = " ".join(expression.split())
                if "esc(" in flat or "safeUrl(" in flat or "(" in flat:
                    continue
                if not re.fullmatch(r"[\w$.\[\]]+", flat) or "." not in flat:
                    continue
                if NUMERIC.search(flat) or flat.startswith(("view.", "state.", "fmt.")):
                    continue
                bare.add(f"{path.name}: {flat}")

    assert bare == set(), (
        "a value is interpolated into HTML without esc()/safeUrl(); wrap it, or "
        "add its property to NUMERIC if it can only ever be a number:\n  "
        + "\n  ".join(sorted(bare))
    )


class TestNothingRunsFromAnAttribute:
    """No handler is written as an attribute, because none of them would run.

    The content security policy sets ``script-src 'self'`` without
    ``'unsafe-hashes'``, so the browser refuses to execute an ``onclick=``
    attribute. It fails silently - the markup is unchanged and only the console
    says anything. Three of them survived the policy going in: the row
    checkbox, the remove button and the contact links each stopped their click
    from reaching the row that way, so ticking a candidate to compare them also
    opened the candidate drawer. A click in a table cannot be simulated here -
    the harness has no DOM - so the source itself is the tripwire.
    """

    # An attribute, not a property: "element.onclick = fn" is set by a script
    # the policy already trusts, and is a normal way to write this.
    HANDLER = re.compile(r"""(?<![.\w])\bon[a-z]{3,}\s*=\s*["']""")

    def test_no_frontend_file_carries_an_event_handler_attribute(self):
        offenders = []
        for path in sorted(
            [*JS_DIR.glob("*.js"), *(BASE_DIR / "frontend").glob("*.html")]
        ):
            for line_number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                if self.HANDLER.search(line):
                    offenders.append(f"{path.name}:{line_number}: {line.strip()}")

        assert offenders == [], (
            "an event handler written as an attribute never runs under the "
            "content security policy; wire it with addEventListener instead:\n  "
            + "\n  ".join(offenders)
        )

    def test_the_tripwire_recognises_one(self):
        # Otherwise a change to the pattern could quietly stop checking.
        assert self.HANDLER.search('<button onclick="go()">')
        assert self.HANDLER.search("<input onchange='go()'>")
        assert not self.HANDLER.search("button.onclick = go;")
        assert not self.HANDLER.search("const once = 'yes'")

    def test_the_row_leaves_its_own_controls_alone(self):
        """The guard that replaced those handlers, named class by class."""
        source = (JS_DIR / "view-candidates.js").read_text(encoding="utf-8")
        guard = re.search(r"if \(event\.target\.closest\(([^)]+)\)\) return;", source)
        assert guard, "the row click handler no longer declines clicks on its controls"
        for control in ("row-tools", "icon-link", "contact-link"):
            assert control in guard.group(1), control
            assert f'class="{control}' in source or f"class=\"cell-sub {control}" in source


class TestADimensionTheJobNeverAskedAbout:
    """It must not be drawn as a full bar worth nothing.

    A dimension the job states no requirement for is left out of the score. Its
    percentage is still a hundred - there was nothing to fail - so drawing the
    usual meter would show a full green bar beside nought points, which reads
    as a strength rather than a question that was never put.
    """

    def test_it_says_not_scored_instead_of_drawing_a_meter(self, rendered):
        html = rendered["ats_card_sparse"]
        rows = re.findall(r"<tr.*?</tr>", html, re.S)
        unscored = [r for r in rows if "Industry" in r or "Certifications" in r]
        assert len(unscored) == 2, html
        for row in unscored:
            assert "not scored" in row, row
            assert "meter" not in row, row

    def test_the_dimensions_the_job_did_state_are_drawn_normally(self, rendered):
        html = rendered["ats_card_sparse"]
        rows = [r for r in re.findall(r"<tr.*?</tr>", html, re.S)
                if "Skills" in r or "Experience" in r]
        assert len(rows) == 2, html
        for row in rows:
            assert "not scored" not in row, row
            assert "pts" in row, row
