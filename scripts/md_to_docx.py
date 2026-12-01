"""Markdown to Word, scoped to the constructs this project's README actually uses.

Headings, paragraphs, bullets, pipe tables, fenced code and horizontal rules,
with bold, inline code, links and the two HTML entities it contains. Written as
a converter rather than retyped by hand so the technical half of the guide keeps
the wording that was reviewed.
"""
import re

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

BOLD = re.compile(r"\*\*(.+?)\*\*")
CODE = re.compile(r"`([^`]+?)`")
LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
AUTOLINK = re.compile(r"<(https?://[^>]+)>")
ITALIC = re.compile(r"(?<![\*\w])\*([^\*\n]+?)\*(?![\*\w])")

ENTITIES = {"&mdash;": "—", "&rarr;": "→", "&amp;": "&",
            "&lt;": "<", "&gt;": ">", "&nbsp;": " "}


def plain(text):
    """Entity-decode and strip link syntax, keeping the visible words."""
    for entity, char in ENTITIES.items():
        text = text.replace(entity, char)
    text = AUTOLINK.sub(r"\1", text)
    text = LINK.sub(r"\1", text)
    return text


def write_inline(paragraph, text, mono_name="Consolas"):
    """Add text to a paragraph, honouring bold, italic and inline code."""
    text = plain(text)
    # One pass: find whichever marker comes first, emit the plain run before it.
    position = 0
    pattern = re.compile(r"\*\*(.+?)\*\*|`([^`]+?)`|(?<![\*\w])\*([^\*\n]+?)\*(?![\*\w])")
    for match in pattern.finditer(text):
        if match.start() > position:
            paragraph.add_run(text[position:match.start()])
        bold, mono, italic = match.group(1), match.group(2), match.group(3)
        if bold is not None:
            paragraph.add_run(bold).bold = True
        elif mono is not None:
            run = paragraph.add_run(mono)
            run.font.name = mono_name
            run.font.size = Pt(9.5)
        else:
            paragraph.add_run(italic).italic = True
        position = match.end()
    if position < len(text):
        paragraph.add_run(text[position:])
    return paragraph


def parse(markdown):
    """Markdown text to a list of blocks."""
    lines = markdown.splitlines()
    blocks = []
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        if stripped.startswith("```"):
            index += 1
            collected = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                collected.append(lines[index])
                index += 1
            index += 1
            if collected:
                blocks.append(("code", "\n".join(collected)))
            continue

        if re.match(r"^#{1,6} ", stripped):
            level = len(stripped) - len(stripped.lstrip("#"))
            blocks.append(("heading", (level, plain(stripped[level:].strip()))))
            index += 1
            continue

        if stripped in ("---", "***", "___"):
            index += 1
            continue

        if stripped.startswith(">"):
            collected = []
            while index < len(lines) and lines[index].strip().startswith(">"):
                collected.append(lines[index].strip().lstrip(">").strip())
                index += 1
            blocks.append(("quote", " ".join(part for part in collected if part)))
            continue

        if stripped.startswith("|"):
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(lines[index].strip())
                index += 1
            cells = []
            for row in rows:
                parts = [p.strip() for p in row.strip("|").split("|")]
                if all(re.fullmatch(r":?-{2,}:?", p) for p in parts if p):
                    continue  # the ---|--- separator
                cells.append(parts)
            if cells:
                blocks.append(("table", cells))
            continue

        if stripped.startswith("- ") or stripped.startswith("* "):
            items = []
            while index < len(lines) and (
                lines[index].strip().startswith("- ") or lines[index].strip().startswith("* ")
            ):
                item = lines[index].strip()[2:]
                index += 1
                # a bullet continued on the next indented line
                while (index < len(lines) and lines[index].startswith("  ")
                       and lines[index].strip()
                       and not lines[index].strip().startswith(("- ", "* ", "|", "#"))):
                    item += " " + lines[index].strip()
                    index += 1
                items.append(item)
            blocks.append(("bullets", items))
            continue

        if not stripped:
            index += 1
            continue

        paragraph = [stripped]
        index += 1
        while index < len(lines) and lines[index].strip() and not re.match(
            r"^(#{1,6} |[-*] |>|\||```|---$)", lines[index].strip()
        ):
            paragraph.append(lines[index].strip())
            index += 1
        blocks.append(("paragraph", " ".join(paragraph)))
    return blocks


def sections(markdown):
    """Group blocks under their level-2 heading, keyed by that heading's text."""
    grouped = {}
    current = None
    for kind, payload in parse(markdown):
        if kind == "heading" and payload[0] == 2:
            current = payload[1]
            grouped[current] = []
            continue
        if kind == "heading" and payload[0] == 1:
            current = None
            continue
        if current is not None:
            grouped[current].append((kind, payload))
    return grouped


def render(doc, blocks, base_level=2, table_style="Light Grid Accent 1"):
    """Write blocks into the document, mapping markdown h3 onto Word headings."""
    for kind, payload in blocks:
        if kind == "heading":
            level, text = payload
            doc.add_heading(text, level=min(base_level + level - 2, 4))
        elif kind == "paragraph":
            write_inline(doc.add_paragraph(), payload)
        elif kind == "bullets":
            for item in payload:
                write_inline(doc.add_paragraph(style="List Bullet"), item)
        elif kind == "quote":
            # A blockquote in the source is a callout in the document. Two
            # shades: a warning the reader must not miss, and an aside.
            warning = payload.lstrip("*").lower().startswith(
                ("please read", "important", "warning", "what the score is for")
            )
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(10)
            paragraph.paragraph_format.space_after = Pt(10)
            paragraph.paragraph_format.left_indent = Inches(0.12)
            paragraph.paragraph_format.right_indent = Inches(0.12)
            write_inline(paragraph, payload)
            properties = paragraph._p.get_or_add_pPr()
            shading = OxmlElement("w:shd")
            shading.set(qn("w:val"), "clear")
            shading.set(qn("w:color"), "auto")
            shading.set(qn("w:fill"), "FFF4CE" if warning else "EAF1FB")
            properties.append(shading)
        elif kind == "code":
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.left_indent = Inches(0.25)
            paragraph.paragraph_format.space_before = Pt(4)
            paragraph.paragraph_format.space_after = Pt(10)
            run = paragraph.add_run(plain(payload))
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(0x24, 0x2B, 0x33)
        elif kind == "table":
            header, *rows = payload
            grid = doc.add_table(rows=1, cols=len(header))
            grid.style = table_style
            for position, text in enumerate(header):
                cell = grid.rows[0].cells[position]
                cell.text = ""
                write_inline(cell.paragraphs[0], text).runs
                for run in cell.paragraphs[0].runs:
                    run.bold = True
            for row in rows:
                cells = grid.add_row().cells
                for position, text in enumerate(row[:len(header)]):
                    cells[position].text = ""
                    write_inline(cells[position].paragraphs[0], text)
            doc.add_paragraph()
