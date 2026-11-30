"""Split structured guideline text into citable passages.

Works on the text produced by `structured_html.extract_structured_text`: Markdown-style
`#` headings, paragraphs separated by blank lines, and `[TABLE]...[/TABLE]` blocks.
Passages follow the document's own structure, so a claim can cite the specific part of
a guideline it relies on. Splitting is deterministic: the same content always yields
the same passage IDs.
"""
from dataclasses import dataclass
from hashlib import sha256
import re

HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?;])\s+")
SLUG_CHARS = re.compile(r"[^a-z0-9]+")
TABLE_START, TABLE_END = "[TABLE]", "[/TABLE]"

@dataclass(frozen=True)
class Passage:
    passage_id: str
    document_id: str
    heading_path: tuple[str, ...]
    text: str
    ordinal: int
    sha256_digest: str

def slugify(text: str, max_length: int = 40) -> str:
    slug = SLUG_CHARS.sub("-", text.lower()).strip("-")[:max_length].strip("-")
    return slug or "section"

def _word_count(text: str) -> int:
    return len(text.split())

def _blocks(content: str):
    """Yield ("heading", level, title), ("table", text) or ("para", text)."""
    lines = content.splitlines()
    para: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line == TABLE_START:
            if para:
                yield ("para", "\n".join(para))
                para = []
            table = [line]
            i += 1
            while i < len(lines) and lines[i].strip() != TABLE_END:
                if lines[i].strip():
                    table.append(lines[i].strip())
                i += 1
            table.append(TABLE_END)
            yield ("table", "\n".join(table))
        elif match := HEADING.match(line):
            if para:
                yield ("para", "\n".join(para))
                para = []
            yield ("heading", len(match.group(1)), match.group(2).strip())
        elif line:
            para.append(line)
        elif para:
            yield ("para", "\n".join(para))
            para = []
        i += 1
    if para:
        yield ("para", "\n".join(para))

def _split_long(text: str, max_words: int) -> list[str]:
    """Split an oversized paragraph at sentence boundaries, then by words if needed."""
    if _word_count(text) <= max_words:
        return [text]
    pieces: list[str] = []
    current: list[str] = []
    for sentence in SENTENCE_BOUNDARY.split(text):
        words = sentence.split()
        while len(words) > max_words:
            if current:
                pieces.append(" ".join(current))
                current = []
            pieces.append(" ".join(words[:max_words]))
            words = words[max_words:]
        if current and len(current) + len(words) > max_words:
            pieces.append(" ".join(current))
            current = []
        current.extend(words)
    if current:
        pieces.append(" ".join(current))
    return pieces

def split_passages(document_id: str, content: str, *, target_words: int = 150,
                   max_words: int = 400) -> tuple[Passage, ...]:
    """Group paragraphs under the same heading into passages of about `target_words`.

    A heading always starts a new passage, no passage of paragraphs exceeds `max_words`,
    and each table becomes one passage of its own, whatever its size.
    """
    if not 0 < target_words <= max_words:
        raise ValueError("Require 0 < target_words <= max_words")
    passages: list[Passage] = []
    slug_counts: dict[str, int] = {}
    stack: list[tuple[int, str]] = []
    group: list[str] = []

    def emit(parts: list[str]) -> None:
        if not parts:
            return
        path = tuple(title for _, title in stack)
        slug = slugify(path[-1]) if path else "body"
        slug_counts[slug] = slug_counts.get(slug, 0) + 1
        text = "\n\n".join(parts)
        passages.append(Passage(f"{document_id}#{slug}-{slug_counts[slug]:02d}", document_id,
                                path, text, len(passages),
                                sha256(text.encode("utf-8")).hexdigest()))

    for block in _blocks(content):
        kind = block[0]
        if kind == "heading":
            emit(group)
            group = []
            level, title = block[1], block[2]
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
        elif kind == "table":
            emit(group)
            group = []
            emit([block[1]])
        else:
            for piece in _split_long(block[1], max_words):
                if group and _word_count("\n".join(group)) + _word_count(piece) > max_words:
                    emit(group)
                    group = []
                group.append(piece)
                if _word_count("\n".join(group)) >= target_words:
                    emit(group)
                    group = []
    emit(group)
    return tuple(passages)
