"""Extract PDF/DOCX/PPTX/TXT text and OCR PNG/JPEG images. Text is returned in sections
(one per PDF page / PPTX slide) so chunks can cite pages."""
import io
import logging
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Optional

from defusedxml.ElementTree import fromstring as safe_fromstring
from defusedxml.common import DefusedXmlException

from app.config import IngestionSettings

logger = logging.getLogger("ingestion.extract")

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ExtractionError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


@dataclass(frozen=True)
class Section:
    page: Optional[int]  # page / slide number; None for formats without pages
    text: str


@dataclass
class Extracted:
    sections: list[Section] = field(default_factory=list)
    page_count: Optional[int] = None

    @property
    def char_count(self) -> int:
        return sum(len(s.text) for s in self.sections)


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------- TXT ----------------
def _extract_txt(data: bytes) -> Extracted:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        if b"\x00" in data[:8192]:
            raise ExtractionError("corrupt_file", "File does not look like a text document")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    return Extracted([Section(None, text)])


# ---------------- OOXML helpers ----------------
def _open_zip(data: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ExtractionError("corrupt_file", "File is not a valid Office document")


def _read_xml(z: zipfile.ZipFile, name: str, limit: int) -> ET.Element:
    try:
        info = z.getinfo(name)
    except KeyError:
        raise ExtractionError("corrupt_file", f"Missing part '{name}' in document")
    if info.file_size > limit:
        raise ExtractionError("file_too_large", "Document part is too large to process safely")
    try:
        return safe_fromstring(z.read(name), forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException:
        raise ExtractionError("corrupt_file", f"Unsafe XML declarations in '{name}'")
    except (ET.ParseError, zipfile.BadZipFile):
        raise ExtractionError("corrupt_file", f"Could not read '{name}'")


def _paragraph_text(p: ET.Element, text_tag: str, break_tags: tuple, tab_tag: Optional[str]) -> str:
    out = []
    for el in p.iter():
        if el.tag == text_tag:
            out.append(el.text or "")
        elif el.tag in break_tags:
            out.append("\n")
        elif tab_tag and el.tag == tab_tag:
            out.append("\t")
    return "".join(out)


# ---------------- DOCX ----------------
def _extract_docx(data: bytes, cfg: IngestionSettings) -> Extracted:
    limit = cfg.max_zip_member_mb * 1024 * 1024
    with _open_zip(data) as z:
        root = _read_xml(z, "word/document.xml", limit)
    paragraphs = (_paragraph_text(p, _W + "t", (_W + "br", _W + "cr"), _W + "tab") for p in root.iter(_W + "p"))
    return Extracted([Section(None, "\n\n".join(t for t in paragraphs if t.strip()))])


# ---------------- PPTX ----------------
def _slide_paths(z: zipfile.ZipFile, limit: int) -> list[str]:
    names = set(z.namelist())
    try:  # real presentation order: presentation.xml -> relationship ids -> slide parts
        pres = _read_xml(z, "ppt/presentation.xml", limit)
        rels = _read_xml(z, "ppt/_rels/presentation.xml.rels", limit)
        targets = {r.get("Id"): r.get("Target") for r in rels.iter(_REL + "Relationship")}
        paths = []
        for sld in pres.iter(_P + "sldId"):
            target = targets.get(sld.get(_R + "id"))
            if target:
                paths.append(target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("ppt", target)))
        paths = [p for p in paths if p in names]
        if paths:
            return paths
    except ExtractionError:
        pass
    numbered = [(int(m.group(1)), n) for n in names if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n))]
    return [n for _, n in sorted(numbered)]


def _extract_pptx(data: bytes, cfg: IngestionSettings) -> Extracted:
    limit = cfg.max_zip_member_mb * 1024 * 1024
    with _open_zip(data) as z:
        paths = _slide_paths(z, limit)
        if not paths:
            raise ExtractionError("corrupt_file", "Presentation contains no slides")
        sections = []
        for number, path in enumerate(paths, start=1):
            root = _read_xml(z, path, limit)
            paras = (_paragraph_text(p, _A + "t", (_A + "br",), None) for p in root.iter(_A + "p"))
            sections.append(Section(number, "\n".join(t for t in paras if t.strip())))
    return Extracted(sections, page_count=len(paths))


# ---------------- PDF ----------------
def _extract_pdf(data: bytes, cfg: IngestionSettings) -> Extracted:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("encrypted_pdf", "PDF is password-protected")
        total = len(reader.pages)
    except ExtractionError:
        raise
    except Exception:
        raise ExtractionError("corrupt_file", "File is not a readable PDF")
    if total > cfg.max_pdf_pages:
        raise ExtractionError("too_many_pages", f"PDF has {total} pages; the limit is {cfg.max_pdf_pages}")
    # PDFium is used only for pages that have little/no embedded text. This keeps
    # ordinary text PDFs fast while making scanned/image-only pages searchable.
    ocr_document = None
    ocr_renderer_error = None
    if cfg.pdf_ocr_enabled:
        try:
            import pypdfium2 as pdfium
            ocr_document = pdfium.PdfDocument(data)
        except Exception as exc:
            ocr_renderer_error = exc
            logger.exception("Could not initialize PDF OCR renderer")

    sections = []
    try:
        for number, page in enumerate(reader.pages, start=1):
            text = ""
            try:
                text = page.extract_text() or ""
            except Exception:  # one unreadable page must not fail the whole document
                logger.warning("Could not extract embedded text from PDF page %d", number)

            if cfg.pdf_ocr_enabled and len(normalize(text)) < cfg.pdf_ocr_min_chars:
                if ocr_document is None:
                    raise ExtractionError("ocr_unavailable", "PDFium renderer could not be initialized for scanned-page OCR") from ocr_renderer_error
                try:
                    import pytesseract
                    pdf_page = ocr_document[number - 1]
                    scale = cfg.pdf_ocr_dpi / 72.0
                    page_width, page_height = pdf_page.get_size()
                    if page_width * scale * page_height * scale > 40_000_000:
                        raise ExtractionError("image_too_large", f"Rendered PDF page {number} exceeds the 40-megapixel OCR limit")
                    bitmap = pdf_page.render(scale=scale)
                    try:
                        image = bitmap.to_pil().convert("L")
                        ocr_text = pytesseract.image_to_string(image, lang=cfg.ocr_language)
                    finally:
                        bitmap.close()
                        pdf_page.close()
                    if len(normalize(ocr_text)) > len(normalize(text)):
                        text = ocr_text
                except ExtractionError:
                    raise
                except ImportError as exc:
                    raise ExtractionError("ocr_unavailable", "PDF OCR dependencies are not installed") from exc
                except pytesseract.TesseractNotFoundError as exc:
                    raise ExtractionError("ocr_unavailable", "Tesseract OCR is not installed in the ingestion runtime") from exc
                except pytesseract.TesseractError as exc:
                    raise ExtractionError("ocr_failed", f"Could not OCR PDF page {number}; check installed language data") from exc
                except Exception:
                    logger.exception("OCR failed for PDF page %d; retaining embedded text", number)
            sections.append(Section(number, text))
    finally:
        if ocr_document is not None:
            ocr_document.close()
    return Extracted(sections, page_count=total)


def _extract_image(data: bytes, cfg: IngestionSettings) -> Extracted:
    try:
        from PIL import Image, ImageOps
        import pytesseract
    except ImportError as exc:
        raise ExtractionError("ocr_unavailable", "Image OCR dependencies are not installed") from exc

    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {"PNG", "JPEG"}:
                raise ExtractionError("corrupt_file", "Image must be PNG or JPEG")
            if source.width * source.height > 40_000_000:
                raise ExtractionError("image_too_large", "Image dimensions exceed the 40-megapixel OCR limit")
            image = ImageOps.exif_transpose(source).convert("L")
            text = pytesseract.image_to_string(image, lang=cfg.ocr_language)
    except ExtractionError:
        raise
    except pytesseract.TesseractNotFoundError as exc:
        raise ExtractionError("ocr_unavailable", "Tesseract OCR is not installed in the ingestion runtime") from exc
    except Exception as exc:
        raise ExtractionError("ocr_failed", "Could not process this image with OCR") from exc
    return Extracted([Section(None, text)])


_HANDLERS = {".docx": _extract_docx, ".pptx": _extract_pptx, ".pdf": _extract_pdf}
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}


def extract_text(filename: str, data: bytes, cfg: IngestionSettings) -> Extracted:
    """Blocking (CPU-bound): call via asyncio.to_thread. Raises ExtractionError."""
    ext = PurePosixPath(filename.lower()).suffix
    if ext == ".txt":
        result = _extract_txt(data)
    elif ext in _HANDLERS:
        result = _HANDLERS[ext](data, cfg)
    elif ext in _IMAGE_EXTENSIONS:
        result = _extract_image(data, cfg)
    else:
        raise ExtractionError("unsupported_file_type", "Unsupported file type. Allowed: PDF, DOCX, PPTX, TXT, PNG, JPEG")
    sections = [Section(s.page, normalize(s.text)) for s in result.sections]
    sections = [s for s in sections if s.text]
    cleaned = Extracted(sections, result.page_count)
    if not sections:
        raise ExtractionError(
            "no_extractable_text",
            "No readable text was extracted. Check the image quality or provide a text-based document.")
    if cleaned.char_count > cfg.max_extracted_chars:
        raise ExtractionError("document_too_large", "Document contains too much text to process")
    return cleaned
