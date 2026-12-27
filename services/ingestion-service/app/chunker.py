"""Recursive character chunker: prefers paragraph, then line, then sentence, then word boundaries.
Chunks never cross page/slide boundaries, so every chunk has an exact page for citations."""
import re
from dataclasses import dataclass
from typing import Optional

from app.extractors import Section

_SEPARATORS = ["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " "]


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    page: Optional[int]


def _split(text: str, size: int, seps: list[str]) -> list[str]:
    """Break text into pieces no longer than `size`, keeping separators attached to the preceding piece."""
    if len(text) <= size:
        return [text]
    for i, sep in enumerate(seps):
        if sep in text:
            parts = text.split(sep)
            pieces: list[str] = []
            for j, part in enumerate(parts):
                piece = part + (sep if j < len(parts) - 1 else "")
                pieces.extend(_split(piece, size, seps[i + 1:]) if len(piece) > size else [piece])
            return pieces
    return [text[k : k + size] for k in range(0, len(text), size)]  # no separator at all: hard split


def _overlap_tail(chunk: str, overlap: int) -> str:
    if overlap <= 0 or not chunk:
        return ""
    tail = chunk[-overlap:]
    if len(chunk) > overlap:  # start on a word boundary instead of mid-word
        m = re.search(r"\s", tail)
        if m:
            tail = tail[m.end():]
    return tail


def split_text(text: str, size: int, overlap: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for piece in _split(text, size, _SEPARATORS):
        if len(current) + len(piece) <= size:
            current += piece
            continue
        if current.strip():
            chunks.append(current.strip())
        tail = _overlap_tail(current, overlap)
        current = tail + piece if len(tail) + len(piece) <= size else piece
    if current.strip():
        chunks.append(current.strip())
    return chunks


def chunk_sections(sections: list[Section], size: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in sections:
        for text in split_text(section.text, size, overlap):
            chunks.append(Chunk(index=len(chunks), text=text, page=section.page))
    return chunks
