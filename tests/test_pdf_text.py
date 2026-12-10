from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from personal_claude_assistant.media.documents import pdf_pages_text, pdf_reading_note, write_pdf_texts


def make_pdf(path, pages):
    """Minimal PDF; a page with text None is blank (like a scan without a text layer)."""
    w = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for text in pages:
        page = w.add_blank_page(width=300, height=300)
        if text is None:
            continue
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 250 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = w._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})}
        )
    w.write(str(path))


def test_pdf_pages_text_markers(tmp_path):
    make_pdf(tmp_path / "t.pdf", ["Hello one", None, "Third page"])
    text = pdf_pages_text(tmp_path / "t.pdf")
    assert "--- page 1 ---\nHello one" in text and "--- page 3 ---\nThird page" in text
    assert "--- page 2 ---" in text


def test_write_pdf_texts_skips_scans(tmp_path):
    make_pdf(tmp_path / "thesis.pdf", ["Chapter one"])
    make_pdf(tmp_path / "scan.pdf", [None, None])
    (tmp_path / "notes.md").write_text("x")
    converted, scanned = write_pdf_texts(tmp_path)
    assert converted == ["thesis.pdf"] and scanned == ["scan.pdf"]
    assert "Chapter one" in (tmp_path / "thesis.txt").read_text()
    assert not (tmp_path / "scan.txt").exists()
    note = pdf_reading_note(converted, scanned)
    assert "thesis.pdf" in note and ".txt" in note and "pages parameter" in note
    assert "scanned" in note and "scan.pdf" in note
    assert pdf_reading_note([], []) == ""
