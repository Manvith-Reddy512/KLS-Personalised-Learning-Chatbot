import random
import re
import io
import zipfile

import pytest

from app.chunker import chunk_sections, split_text
from app.config import IngestionSettings
from app.extractors import ExtractionError, Section, extract_text, normalize
from tests.builders import make_docx, make_pdf, make_pptx

CFG = IngestionSettings()


@pytest.mark.parametrize('declaration', [
    '<!DOCTYPE document [<!ENTITY example "expanded">]>',
    '<!DOCTYPE document SYSTEM "file:///etc/passwd">',
    '<!DOCTYPE document [' + '<!ATTLIST document a CDATA #IMPLIED>' * 1000 + ']>',
])
def test_office_xml_rejects_dtds_and_entities(declaration):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        archive.writestr('word/document.xml', declaration + '<document/>')
    with pytest.raises(ExtractionError) as error:
        extract_text('unsafe.docx', payload.getvalue(), CFG)
    assert error.value.code == 'corrupt_file'
    assert 'Unsafe XML' in error.value.message


def run(name, data, cfg=CFG):
    return extract_text(name, data, cfg)


def code(name, data, cfg=CFG):
    with pytest.raises(ExtractionError) as e:
        run(name, data, cfg)
    return e.value.code


# ---------------- TXT ----------------
def test_txt_encodings_and_normalisation():
    assert run("a.txt", "héllo\r\n\r\n\r\n\r\nwörld   x".encode("utf-8-sig")).sections[0].text == "héllo\n\nwörld x"
    assert run("a.txt", b"caf\xe9 au lait").sections[0].text == "café au lait"             # cp1252 fallback
    assert run("a.txt", "utf16 text".encode("utf-16")).sections[0].text == "utf16 text"
    assert run("A.TXT", b"upper-case extension").page_count is None


def test_txt_rejects_binary_and_blank():
    assert code("a.txt", b"abc\x00\x01binary") == "corrupt_file"
    assert code("a.txt", b"   \n\n \t ") == "no_extractable_text"


def test_unsupported_extension():
    assert code("a.exe", b"x") == "unsupported_file_type"
    assert code("noext", b"x") == "unsupported_file_type"


# ---------------- DOCX ----------------
def test_docx_paragraphs_tables_tabs_and_breaks():
    table = ('<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell A</w:t></w:r></w:p></w:tc>'
             '<w:tc><w:p><w:r><w:t>Cell B</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
    special = '<w:p><w:r><w:t>one</w:t><w:tab/><w:t>two</w:t><w:br/><w:t>three</w:t></w:r></w:p>'
    out = run("n.docx", make_docx(["Title", "Body text"], extra_inner=table + special))
    assert out.page_count is None and len(out.sections) == 1
    text = out.sections[0].text
    assert text.startswith("Title\n\nBody text") and "Cell A" in text and "Cell B" in text
    assert "one two\nthree" in text


def test_docx_errors():
    assert code("n.docx", b"not a zip") == "corrupt_file"
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("other.xml", "<x/>")
    assert code("n.docx", buf.getvalue()) == "corrupt_file"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><unclosed>")
    assert code("n.docx", buf.getvalue()) == "corrupt_file"
    assert code("n.docx", make_docx(["", "  "])) == "no_extractable_text"


def test_docx_zip_bomb_guard():
    big = make_docx(["x" * 3_000_000])
    assert len(big) < 100_000                                           # compresses to almost nothing
    assert code("n.docx", big, IngestionSettings(max_zip_member_mb=1)) == "file_too_large"


# ---------------- PPTX ----------------
def test_pptx_slides_become_numbered_sections():
    out = run("s.pptx", make_pptx([["Intro", "Welcome"], ["Methods"], ["Results", "42"]]))
    assert out.page_count == 3
    assert [(s.page, s.text) for s in out.sections] == [(1, "Intro\nWelcome"), (2, "Methods"), (3, "Results\n42")]


def test_pptx_follows_presentation_order_not_file_names():
    out = run("s.pptx", make_pptx([["first file"], ["second file"]], presentation_order=[2, 1]))
    assert [s.text for s in out.sections] == ["second file", "first file"]


def test_pptx_falls_back_to_numeric_order_without_rels():
    out = run("s.pptx", make_pptx([["a"], ["b"], ["c"], ["d"], ["e"], ["f"], ["g"], ["h"], ["i"], ["j"]], with_presentation=False))
    assert [s.text for s in out.sections] == list("abcdefghij")         # slide10 sorts after slide9


def test_pptx_skips_empty_slides_but_keeps_numbers():
    out = run("s.pptx", make_pptx([["one"], [], ["three"]]))
    assert [(s.page, s.text) for s in out.sections] == [(1, "one"), (3, "three")] and out.page_count == 3


# ---------------- PDF ----------------
def test_pdf_pages_with_numbers():
    out = run("p.pdf", make_pdf(["First page about cells", "Second page about (mitochondria)"]))
    assert out.page_count == 2
    assert out.sections[0] == Section(1, "First page about cells")
    assert out.sections[1] == Section(2, "Second page about (mitochondria)")


def test_pdf_blank_page_still_reports_no_extractable_text_when_ocr_finds_nothing():
    with pytest.raises(ExtractionError) as e:
        run("scan.pdf", make_pdf(["", ""]))
    assert e.value.code == "no_extractable_text" and "readable text" in e.value.message
    assert [s.page for s in run("m.pdf", make_pdf(["", "only page two"])).sections] == [2]


def test_scanned_pdf_page_uses_ocr_fallback(monkeypatch):
    import pytesseract
    monkeypatch.setattr(pytesseract, "image_to_string", lambda image, lang="eng": "OCR extracted scanned page text")
    out = run("scan.pdf", make_pdf([""]))
    assert out.page_count == 1
    assert out.sections == [Section(1, "OCR extracted scanned page text")]


def test_pdf_corrupt_and_too_many_pages():
    assert code("p.pdf", b"%PDF-1.4 garbage that is not a pdf") == "corrupt_file"
    assert code("p.pdf", make_pdf(["a", "b", "c"]), IngestionSettings(max_pdf_pages=2)) == "too_many_pages"


def test_extracted_text_size_limit():
    assert code("a.txt", b"word " * 1000, IngestionSettings(max_extracted_chars=1000)) == "document_too_large"


def test_normalize():
    assert normalize("a \t b\x00\x07\n \n\n\n\nc\u00a0d ") == "a b\n\nc d"


# ---------------- chunker ----------------
def words(text):
    return set(re.findall(r"\w+", text))


def test_chunks_respect_size_overlap_and_keep_all_content():
    rnd = random.Random(7)
    vocab = [f"word{i}" for i in range(400)]
    paragraphs = [" ".join(rnd.choice(vocab) + ("." if rnd.random() < 0.1 else "") for _ in range(rnd.randint(5, 120)))
                  for _ in range(40)]
    text = "\n\n".join(paragraphs)
    chunks = split_text(text, 300, 60)
    assert len(chunks) > 20 and all(0 < len(c) <= 300 for c in chunks)
    assert words(" ".join(chunks)) == words(text)                        # nothing lost
    shared = sum(1 for a, b in zip(chunks, chunks[1:]) if words(a) & words(b))
    assert shared > len(chunks) * 0.8                                    # neighbours overlap


def test_small_text_is_one_chunk_and_zero_overlap_works():
    assert split_text("short text", 1000, 150) == ["short text"]
    chunks = split_text("alpha beta. " * 50, 100, 0)
    assert all(len(c) <= 100 for c in chunks) and len(chunks) > 3


def test_long_unbroken_token_is_hard_split():
    chunks = split_text("x" * 2500, 1000, 100)
    assert all(len(c) <= 1000 for c in chunks) and "".join(chunks).count("x") >= 2500


def test_prefers_paragraph_boundaries():
    para = "Sentence one is here. Sentence two follows."
    chunks = split_text("\n\n".join([para] * 6), 100, 0)
    assert chunks and all(c.count("Sentence one") == c.count("Sentence two") for c in chunks)


def test_sections_keep_pages_and_global_indexes_and_never_mix():
    sections = [Section(1, "page one " * 80), Section(None, "tail"), Section(3, "page three " * 80)]
    chunks = chunk_sections(sections, 200, 30)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert {c.page for c in chunks} == {1, None, 3}
    assert all("three" not in c.text for c in chunks if c.page == 1)
    assert all("one" not in c.text for c in chunks if c.page == 3)
    assert chunk_sections([], 200, 30) == []


def test_overlap_must_be_smaller_than_chunk_size():
    with pytest.raises(ValueError):
        IngestionSettings(chunk_size=500, chunk_overlap=500)
