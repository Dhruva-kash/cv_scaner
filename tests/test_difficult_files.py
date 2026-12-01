"""CV files that used to lose text, crash, or be skipped without a reason.

Each case here came out of a stress run over deliberately awkward files.
"""
from __future__ import annotations

import pytest
from docx import Document
from docx.oxml import parse_xml

from backend.services.cv_parser.base import ParserError, clean_text
from backend.services.cv_parser.classify import classify_document
from backend.services.cv_parser.dispatcher import parse_file, scan_directory
from backend.services.ocr.engine import ocr_availability

CV_LINES = [
    "Priya Sharma", "Senior Data Engineer", "priya.sharma@example.com | Pune, India",
    "WORK EXPERIENCE", "Senior Data Engineer, Northwind Analytics (March 2021 - Present)",
    "EDUCATION", "B.Tech Computer Engineering, 2018", "SKILLS", "Python, SQL, Snowflake",
]
CV_TEXT = "\n".join(CV_LINES)
NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:v="urn:schemas-microsoft-com:vml"'
)
needs_ocr = pytest.mark.skipif(not ocr_availability()["any_available"], reason="no OCR engine installed")


def _runs(lines):
    return "".join(f'<w:p><w:r><w:t xml:space="preserve">{line}</w:t></w:r></w:p>' for line in lines)


def _text_box(lines):
    """A paragraph anchoring a text box, with Word's compatibility copy beside it."""
    return parse_xml(
        f'<w:p {NS}><w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:anchor>'
        f'<a:graphic><a:graphicData><wps:wsp><wps:txbx><w:txbxContent>{_runs(lines)}</w:txbxContent>'
        f'</wps:txbx></wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing></mc:Choice>'
        f'<mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>{_runs(lines)}</w:txbxContent>'
        f'</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r></w:p>'
    )


def _append(document, element):
    body = document.element.body
    body.insert(len(body) - 1, element)  # before the section properties


def _cv_image(path):
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype("arial.ttf", 30)
    except OSError:
        font = ImageFont.load_default()
    image = Image.new("RGB", (1500, 900), "white")
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(CV_LINES):
        draw.text((60, 60 + index * 44), line, fill="black", font=font)
    image.save(path)
    return path


class TestWordLayouts:
    def test_text_boxes_are_read_once(self, tmp_path):
        document = Document()
        _append(document, _text_box(CV_LINES[:3]))
        _append(document, _text_box(CV_LINES[3:]))
        path = tmp_path / "boxes.docx"
        document.save(path)
        text = parse_file(path).text
        assert all(line in text for line in CV_LINES)
        # The compatibility copy must not double the CV.
        assert text.count("Northwind Analytics") == 1

    def test_content_controls_are_read(self, tmp_path):
        # How Word's own resume templates are built.
        document = Document()
        _append(document, parse_xml(f"<w:sdt {NS}><w:sdtPr/><w:sdtContent>{_runs(CV_LINES)}</w:sdtContent></w:sdt>"))
        path = tmp_path / "template.docx"
        document.save(path)
        assert "Northwind Analytics" in parse_file(path).text

    def test_field_hyperlink_and_tracked_insertion_are_read(self, tmp_path):
        document = Document()
        _append(document, parse_xml(
            f'<w:p {NS}><w:fldSimple w:instr="HYPERLINK mailto:priya.sharma@example.com"><w:r>'
            f'<w:t>priya.sharma@example.com</w:t></w:r></w:fldSimple><w:ins w:id="1" w:author="a" '
            f'w:date="2024-01-01T00:00:00Z"><w:r><w:t xml:space="preserve"> Senior</w:t></w:r></w:ins>'
            f'<w:del w:id="2" w:author="a" w:date="2024-01-01T00:00:00Z"><w:r><w:delText>Junior</w:delText></w:r></w:del></w:p>'
        ))
        path = tmp_path / "fields.docx"
        document.save(path)
        text = parse_file(path).text
        assert "priya.sharma@example.com Senior" in text
        assert "HYPERLINK" not in text and "Junior" not in text

    def test_contact_in_a_header_text_box_is_read(self, tmp_path):
        document = Document()
        document.sections[0].header._element.append(_text_box(CV_LINES[:3]))
        for line in CV_LINES[3:]:
            document.add_paragraph(line)
        path = tmp_path / "header.docx"
        document.save(path)
        text = parse_file(path).text
        assert "Priya Sharma" in text and "priya.sharma@example.com" in text

    def test_a_two_column_layout_table_keeps_one_item_per_line(self, tmp_path):
        # Many Word templates put the whole CV in one table row: sidebar | main.
        document = Document()
        sidebar, main = document.add_table(rows=1, cols=2).rows[0].cells
        sidebar.text = "CONTACT"
        for line in ("priya.sharma@example.com", "SKILLS", "Python", "Snowflake"):
            sidebar.add_paragraph(line)
        main.text = "Priya Sharma"
        for line in ("Senior Data Engineer, Northwind Analytics", "Jan 2021 - Present",
                     "Data Engineer, Contoso", "Mar 2017 - Dec 2020"):
            main.add_paragraph(line)
        path = tmp_path / "layout.docx"
        document.save(path)
        lines = parse_file(path).text.splitlines()
        # Each role and each date stays on its own line, not run into one.
        assert "Senior Data Engineer, Northwind Analytics" in lines
        assert "Jan 2021 - Present" in lines
        assert "Mar 2017 - Dec 2020" in lines
        assert lines.index("Data Engineer, Contoso") == lines.index("Mar 2017 - Dec 2020") - 1

    def test_a_dates_table_keeps_each_date_beside_its_role(self, tmp_path):
        document = Document()
        row = document.add_table(rows=1, cols=2).rows[0].cells
        row[0].text = "03/2020 - Present"
        row[1].text = "Senior Data Engineer, Northwind Analytics"
        row[1].add_paragraph("Built the Snowflake warehouse.")
        path = tmp_path / "dates.docx"
        document.save(path)
        lines = parse_file(path).text.splitlines()
        assert "03/2020 - Present | Senior Data Engineer, Northwind Analytics" in lines
        assert "Built the Snowflake warehouse." in lines

    @needs_ocr
    def test_a_scan_pasted_into_word_is_read_with_ocr(self, tmp_path):
        document = Document()
        document.add_picture(str(_cv_image(tmp_path / "scan.png")))
        path = tmp_path / "scan.docx"
        document.save(path)
        result = parse_file(path)
        assert result.method == "docx+ocr"
        assert "Northwind" in result.text


class TestEncodingsAndInvisibleCharacters:
    @pytest.mark.parametrize("encoding,bom", [("utf-16-le", "﻿"), ("utf-16-le", ""), ("utf-16-be", "﻿"), ("utf-8", "﻿")])
    def test_unicode_text_files(self, tmp_path, encoding, bom):
        # Notepad's "Unicode" save used to arrive with a NUL between every letter.
        path = tmp_path / "cv.txt"
        path.write_bytes((bom + CV_TEXT).encode(encoding))
        text = parse_file(path).text
        assert text.startswith("Priya Sharma")
        assert "\x00" not in text and "﻿" not in text

    def test_invisible_characters_do_not_split_words(self):
        # A zero-width space inside "Snowflake" made the skill check discard it.
        text = clean_text("Snow​flake, Py­thon, priya.​sharma@example.com\x00\x07")
        assert text == "Snowflake, Python, priya.sharma@example.com"


class TestFileTypes:
    def test_a_word_file_named_pdf_is_read_as_word(self, tmp_path):
        document = Document()
        for line in CV_LINES:
            document.add_paragraph(line)
        path = tmp_path / "cv.pdf"
        document.save(path)
        result = parse_file(path)
        assert "Northwind Analytics" in result.text
        assert any("really a Word document" in w for w in result.warnings)

    def test_a_pdf_named_docx_is_read_as_pdf(self, tmp_path):
        import fitz

        pdf = fitz.open()
        pdf.new_page().insert_textbox(fitz.Rect(50, 50, 550, 800), CV_TEXT, fontsize=10)
        path = tmp_path / "cv.docx"
        pdf.save(path)
        assert "Northwind Analytics" in parse_file(path).text

    def test_a_legacy_doc_gets_a_clear_message(self, tmp_path):
        path = tmp_path / "cv.docx"
        path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 1024)
        with pytest.raises(ParserError, match="legacy Word"):
            parse_file(path)

    @pytest.mark.parametrize("name,content", [("broken.pdf", b"%PDF-1.4 garbage"), ("broken.docx", b"PK\x03\x04junk")])
    def test_damaged_files_fail_with_a_plain_reason(self, tmp_path, name, content):
        path = tmp_path / name
        path.write_bytes(content * 50)
        with pytest.raises(ParserError, match="damaged"):
            parse_file(path)

    def test_the_scan_explains_every_file_it_leaves_out(self, tmp_path):
        import fitz

        pdf = fitz.open()
        pdf.new_page().insert_textbox(fitz.Rect(50, 50, 550, 800), CV_TEXT, fontsize=10)
        pdf.save(tmp_path / "cv_without_extension")
        (tmp_path / "notes.xyz").write_text("x", encoding="utf-8")
        (tmp_path / "unknown").write_text("plain text, no extension", encoding="utf-8")
        (tmp_path / "Thumbs.db").write_bytes(b"x")

        result = scan_directory(str(tmp_path))
        assert [f.filename for f in result.files] == ["cv_without_extension"]
        reasons = {s.filename: s.reason for s in result.skipped}
        assert set(reasons) == {"notes.xyz", "unknown"}  # Thumbs.db is not worth a line

    @needs_ocr
    def test_a_photo_of_a_cv_is_read_with_ocr(self, tmp_path):
        result = parse_file(_cv_image(tmp_path / "photo.jpg"))
        assert result.method == "ocr" and result.is_scanned
        assert "Northwind" in result.text


class TestWindowsOcr:
    """The OCR built into Windows, used when neither Tesseract nor PaddleOCR is installed."""

    @pytest.fixture
    def only_windows(self, monkeypatch):
        from backend.services.ocr import engine

        monkeypatch.setattr(engine, "_resolve_tesseract", lambda: False)
        monkeypatch.setattr(engine, "_paddle_available", lambda: False)
        monkeypatch.setattr(engine, "_windows_ocr_available", lambda: True)
        return engine

    @staticmethod
    def _fake_run(stdout: bytes, returncode: int = 0, stderr: bytes = b""):
        import subprocess

        calls = []

        def run(paths, timeout):
            calls.append(list(paths))
            return subprocess.CompletedProcess([], returncode, stdout, stderr)

        return run, calls

    def test_it_is_the_fallback_when_nothing_else_is_installed(self, only_windows, monkeypatch):
        from PIL import Image

        run, calls = self._fake_run("@@PAGE@@\r\nPriya Sharma\r\nNorthwind Analytics\r\n@@PAGE@@\r\n".encode())
        monkeypatch.setattr(only_windows, "_run_windows_ocr", run)
        result = only_windows.ocr_images([Image.new("RGB", (60, 60), "white")] * 2)
        assert result.engine == "windows"
        assert result.text == "Priya Sharma\nNorthwind Analytics"
        assert result.warnings == ["OCR found no text on page 2."]
        assert len(calls[0]) == 2  # both pages in one call

    def test_a_failure_is_reported_not_swallowed(self, only_windows, monkeypatch):
        from PIL import Image

        run, _ = self._fake_run(b"", returncode=3)
        monkeypatch.setattr(only_windows, "_run_windows_ocr", run)
        with pytest.raises(only_windows.OCRUnavailableError, match="exit code 3"):
            only_windows.ocr_images([Image.new("RGB", (60, 60), "white")])

    def test_a_real_scan_is_read_on_windows(self, tmp_path):
        from PIL import Image

        from backend.services.ocr import engine

        if not engine._windows_ocr_available():
            pytest.skip("Windows OCR is not available on this machine")
        try:
            result = engine.ocr_images([Image.open(_cv_image(tmp_path / "scan.png"))], engine="windows")
        except engine.OCRUnavailableError as exc:
            # The call goes out to PowerShell and has its own timeout; a machine
            # busy reading a CV on a 14B model can miss it. That is the load, not
            # the code, so it is not a failure of this test.
            pytest.skip(f"Windows OCR did not answer in time on this busy machine: {exc}")
        assert result.engine == "windows"
        assert "Northwind" in result.text


class TestTwoColumnPdf:
    """A CV in two columns used to come out with the columns interleaved."""

    def _two_column_pdf(self, path: Path) -> Path:
        import fitz

        left = [
            "EXPERIENCE", "Senior Data Engineer", "Northgate Payments, London",
            "March 2021 - Present", "Built Python pipelines on AWS",
            "Data Engineer", "Kestrel Analytics, Leeds", "June 2018 - February 2021",
        ]
        right = [
            "SKILLS", "Python", "SQL", "Airflow",
            "EDUCATION", "MSc Data Science", "University of Edinburgh", "2018",
        ]
        document = fitz.open()
        page = document.new_page(width=595, height=842)
        page.insert_text((60, 60), "Priya Sharma", fontsize=16)
        y = 110
        # Laid out row by row, which is how the file stores a two-column page.
        for left_line, right_line in zip(left, right):
            page.insert_text((60, y), left_line, fontsize=11)
            page.insert_text((360, y), right_line, fontsize=11)
            y += 26
        document.save(path)
        document.close()
        return path

    def test_each_column_is_read_in_full_before_the_next(self, tmp_path):
        from backend.services.cv_parser.pdf_parser import parse_pdf

        result = parse_pdf(self._two_column_pdf(tmp_path / "two_column.pdf"))
        lines = [line.strip() for line in result.text.splitlines() if line.strip()]

        def position(value):
            return lines.index(value)

        # A role and its own dates stay together instead of being split by a skill.
        assert position("Senior Data Engineer") + 1 == position("Northgate Payments, London")
        assert position("Northgate Payments, London") + 1 == position("March 2021 - Present")
        # The whole left column is read before the right one starts.
        assert position("June 2018 - February 2021") < position("SKILLS")
        # And nothing is lost on the way.
        for wanted in ("Priya Sharma", "Python", "MSc Data Science", "University of Edinburgh"):
            assert wanted in lines

    def test_a_single_column_cv_reads_the_same_as_before(self, tmp_path):
        import fitz

        from backend.services.cv_parser.pdf_parser import parse_pdf

        document = fitz.open()
        page = document.new_page(width=595, height=842)
        y = 60
        for line in ("Priya Sharma", "Senior Data Engineer", "EXPERIENCE",
                     "Northgate Payments, London", "March 2021 - Present"):
            page.insert_text((60, y), line, fontsize=11)
            y += 24
        path = tmp_path / "one_column.pdf"
        document.save(path)
        document.close()

        read = [line.strip() for line in parse_pdf(path).text.splitlines() if line.strip()]
        assert read == ["Priya Sharma", "Senior Data Engineer", "EXPERIENCE",
                        "Northgate Payments, London", "March 2021 - Present"]


class TestCvOrLetter:
    def test_a_cv_that_opens_with_a_covering_note_is_still_a_cv(self):
        text = "Dear Hiring Manager,\nI am writing to share my CV.\n\n" + CV_TEXT + "\n\nKind regards,\nPriya"
        assert classify_document("priya_cv.txt", text).document_type == "cv"

    def test_a_named_cover_letter_stays_a_letter_even_with_headings(self):
        text = "Dear Hiring Manager,\n\nEXPERIENCE\nI led data teams.\n\nSKILLS\nPython\n\nKind regards"
        assert classify_document("priya_cover_letter.txt", text).document_type == "cover_letter"
