"""Upload validation: filename sanitising, extension allow-list and content sniffing."""
import io
import warnings
import zipfile
from pathlib import PurePosixPath

from PIL import Image

from shared.common.errors import AppError

ALLOWED_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_REQUIRED_ZIP_MEMBER = {".docx": "word/document.xml", ".pptx": "ppt/presentation.xml"}
_IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}
_MAX_IMAGE_PIXELS = 40_000_000
_BAD_CHARS = set('<>:"|?*\\/')


def sanitize_filename(name: str) -> str:
    """Basename only, printable characters, no path tricks, max 200 chars (extension kept)."""
    name = name.replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if c.isprintable() and c not in _BAD_CHARS).strip(" .")
    if len(name) > 200:
        suffix = PurePosixPath(name).suffix[:10]
        name = name[: 200 - len(suffix)] + suffix
    return name


def validate_upload(filename: str, data: bytes) -> tuple[str, str, str]:
    """Returns (safe_filename, extension, content_type) or raises AppError 415/422."""
    safe = sanitize_filename(filename or "")
    if not safe:
        raise AppError(422, "invalid_filename", "A file name is required")
    ext = PurePosixPath(safe).suffix.lower()
    if ext not in ALLOWED_TYPES:
        raise AppError(415, "unsupported_file_type", "Unsupported file type. Allowed: PDF, DOCX, PPTX, TXT, PNG, JPEG")

    ok = False
    if ext == ".pdf":
        ok = b"%PDF-" in data[:1024]
    elif ext in _REQUIRED_ZIP_MEMBER:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                ok = _REQUIRED_ZIP_MEMBER[ext] in z.namelist()
        except zipfile.BadZipFile:
            ok = False
    elif ext in _IMAGE_FORMATS:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as image:
                    ok = image.format == _IMAGE_FORMATS[ext] and image.width * image.height <= _MAX_IMAGE_PIXELS
                    image.verify()
        except (Image.DecompressionBombError, Image.DecompressionBombWarning, OSError, ValueError):
            ok = False
    else:  # .txt: reject binary (NUL bytes) unless it is UTF-16 with a BOM
        ok = data[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" not in data[:8192]
    if not ok:
        raise AppError(415, "file_content_mismatch", f"File content is not a valid {ext[1:].upper()} document")
    return safe, ext, ALLOWED_TYPES[ext]
