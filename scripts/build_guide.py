"""Build the Word guide from README.md.

    python scripts/build_guide.py

README.md is the source. This adds a cover, a contents list derived from the
headings themselves, and Word styling; it writes no prose of its own, so the two
documents cannot say different things. Edit README.md, run this, and the guide
matches it again.

Needs python-docx, which is already in requirements.txt for reading .docx CVs.
"""
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor

import md_to_docx as md

README = PROJECT / "README.md"
OUT = PROJECT / "Local ATS - Complete Guide.docx"

INK = RGBColor(0x1F, 0x2A, 0x37)
MUTED = RGBColor(0x5B, 0x66, 0x73)
ACCENT = RGBColor(0x1A, 0x4F, 0x9C)

# Said in the README to whoever edits it; it would only puzzle a reader of the
# document it produces.
SKIP_PREFIX = "**This file is the single source"

doc = Document()

normal = doc.styles["Normal"]
normal.font.name = "Calibri"
normal.font.size = Pt(11)
normal.font.color.rgb = INK
normal.paragraph_format.space_after = Pt(8)
normal.paragraph_format.line_spacing = 1.15

for level, size, colour in ((1, 19, ACCENT), (2, 14, ACCENT), (3, 12, INK), (4, 11, INK)):
    style = doc.styles[f"Heading {level}"]
    style.font.name = "Calibri"
    style.font.size = Pt(size)
    style.font.bold = True
    style.font.color.rgb = colour
    style.paragraph_format.space_before = Pt(16 if level == 1 else 12)
    style.paragraph_format.space_after = Pt(6)

for section in doc.sections:
    section.left_margin = section.right_margin = Inches(1.0)
    section.top_margin = section.bottom_margin = Inches(0.9)

blocks = md.parse(open(README, encoding="utf-8").read())

# -------------------------------------------------------------- cover page
title_text = next(text for kind, (level, text) in
                  ((k, p) for k, p in blocks if k == "heading") if level == 1)
name, _, descriptor = title_text.partition("\u2014")

title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
title.paragraph_format.space_before = Pt(105)
run = title.add_run(name.strip())
run.font.size = Pt(42)
run.font.bold = True
run.font.color.rgb = ACCENT

subtitle = doc.add_paragraph()
subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = subtitle.add_run(descriptor.strip())
run.font.size = Pt(16)
run.font.color.rgb = MUTED

tagline = doc.add_paragraph()
tagline.alignment = WD_ALIGN_PARAGRAPH.CENTER
tagline.paragraph_format.space_before = Pt(26)
run = tagline.add_run("Complete Guide")
run.font.size = Pt(20)
run.font.bold = True

sub = doc.add_paragraph()
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = sub.add_run("User manual and technical reference")
run.font.size = Pt(12)
run.font.color.rgb = MUTED

meta = doc.add_paragraph()
meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
meta.paragraph_format.space_before = Pt(36)
run = meta.add_run(
    "Version 1.0.0\nNovember 2026\n\n"
    "Everything runs on your own computer.\nNo CV ever leaves this machine."
)
run.font.size = Pt(11)
run.font.color.rgb = MUTED

doc.add_page_break()

# ------------------------------------------- contents, from the headings
parts = []
for kind, payload in blocks:
    if kind != "heading":
        continue
    level, text = payload
    if level == 1 and text.lower().startswith("part "):
        parts.append((text, []))
    elif level == 2 and parts:
        parts[-1][1].append(text)

doc.add_heading("What's in this guide", level=1)
for part_name, titles in parts:
    doc.add_heading(part_name, level=2)
    grid = doc.add_table(rows=0, cols=2)
    grid.style = "Light Grid Accent 1"
    grid.alignment = WD_TABLE_ALIGNMENT.CENTER
    half = (len(titles) + 1) // 2
    for left, right in zip(titles[:half], titles[half:] + [""] * half):
        cells = grid.add_row().cells
        cells[0].text = ""
        cells[0].paragraphs[0].add_run(left)
        cells[1].text = ""
        cells[1].paragraphs[0].add_run(right)
        for cell in cells:
            cell.width = Inches(3.1)
    doc.add_paragraph()


def part_page(text):
    doc.add_page_break()
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(150)
    label, _, heading = text.partition("\u2014")
    top = doc.add_paragraph()
    top.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = top.add_run(label.strip())
    run.font.size = Pt(13)
    run.font.color.rgb = MUTED
    main = doc.add_paragraph()
    main.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = main.add_run(heading.strip() or label.strip())
    run.font.size = Pt(28)
    run.font.bold = True
    run.font.color.rgb = ACCENT
    doc.add_page_break()


# ---------------------------------------------------- the document itself
seen_title = False
pending = []
for kind, payload in blocks:
    if kind == "heading" and payload[0] == 1:
        if not seen_title:
            seen_title = True          # the document title, already on the cover
            continue
        md.render(doc, pending, base_level=1)
        pending = []
        part_page(payload[1])
        continue
    if kind == "paragraph" and payload.startswith(SKIP_PREFIX):
        continue
    if kind == "heading":
        level, text = payload
        pending.append(("heading", (level, text)))
        continue
    pending.append((kind, payload))

md.render(doc, pending, base_level=1)

closing = doc.add_paragraph()
closing.alignment = WD_ALIGN_PARAGRAPH.CENTER
closing.paragraph_format.space_before = Pt(20)
run = closing.add_run(
    "Local ATS runs entirely on your own computer.\n"
    "No candidate data is sent anywhere."
)
run.italic = True
run.font.color.rgb = MUTED

doc.save(OUT)
print(f"written: {OUT}")
print(f"  parts: {[name for name, _ in parts]}")
print(f"  sections: {sum(len(t) for _, t in parts)}")
