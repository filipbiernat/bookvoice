"""Pure text helpers: normalisation, chapter titles, chunking and file names."""

from __future__ import annotations

import re
from collections.abc import Iterable

#: Splits single-line headings such as ``"Chapter 1 The Beginning"`` into a
#: label (``"Chapter 1"``) and a subtitle (``"The Beginning"``).
DEFAULT_HEADING_PATTERN = re.compile(
    r"^((?:chapter|part|book|rozdział|część|księga|kapitel|teil|chapitre|partie|"
    r"capítulo|capitolo|parte)\s+(?:\d+|[ivxlcdm]+)\b|prolog(?:ue)?|epilog(?:ue)?)"
    r"[\s.:\-\u2013\u2014]+(\S.*)$",
    re.IGNORECASE,
)

#: Sentinel paragraph marking a scene break (``***``, ``<hr/>``, ...) inside a chapter.
SCENE_BREAK = "\u2042"  # ⁂ ASTERISM

_WHITESPACE = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"[.!?…][\"'”»)\]]*\s")
_FORBIDDEN_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MAX_FILENAME_LENGTH = 120

_PL_HEADING_NUMBER = re.compile(r"^(rozdział|tom|część|księga)\s+(\d+|[ivxlcdm]+)$", re.IGNORECASE)
_PL_FEMININE_HEADINGS = frozenset({"część", "księga"})
_ROMAN_RE = re.compile(
    r"^(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$",
    re.IGNORECASE,
)
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
_PL_ORD_UNITS = (
    "",
    "pierwszy",
    "drugi",
    "trzeci",
    "czwarty",
    "piąty",
    "szósty",
    "siódmy",
    "ósmy",
    "dziewiąty",
    "dziesiąty",
    "jedenasty",
    "dwunasty",
    "trzynasty",
    "czternasty",
    "piętnasty",
    "szesnasty",
    "siedemnasty",
    "osiemnasty",
    "dziewiętnasty",
)
_PL_ORD_TENS = (
    "",
    "",
    "dwudziesty",
    "trzydziesty",
    "czterdziesty",
    "pięćdziesiąty",
    "sześćdziesiąty",
    "siedemdziesiąty",
    "osiemdziesiąty",
    "dziewięćdziesiąty",
)
_PL_CARD_HUNDREDS = (
    "",
    "sto",
    "dwieście",
    "trzysta",
    "czterysta",
    "pięćset",
    "sześćset",
    "siedemset",
    "osiemset",
    "dziewięćset",
)
_PL_ORD_HUNDREDS = (
    "",
    "setny",
    "dwusetny",
    "trzysetny",
    "czterysetny",
    "pięćsetny",
    "sześćsetny",
    "siedemsetny",
    "osiemsetny",
    "dziewięćsetny",
)


def normalize_whitespace(text: str) -> str:
    """Collapse all whitespace (including non-breaking spaces) to single spaces."""
    return _WHITESPACE.sub(" ", text.replace("\u00a0", " ")).strip()


def format_heading(lines: Iterable[str], pattern: re.Pattern[str] | None = None) -> str:
    """Build a display title such as ``"Chapter 1 - The Beginning"`` from heading lines.

    Multi-line headings (``<h1>Chapter 1<br/>The Beginning</h1>``) are joined with
    ``" - "``. Single-line headings are split with ``pattern`` when it matches.
    """
    parts = [p for p in (normalize_whitespace(line) for line in lines) if p]
    if not parts:
        return ""
    if len(parts) > 1:
        return " - ".join(parts)
    title = parts[0]
    if pattern is not None and (match := pattern.match(title)):
        return f"{match.group(1)} - {match.group(2)}"
    return title


def _parse_heading_number(token: str) -> int | None:
    if token.isdigit():
        value = int(token)
        return value if 1 <= value <= 999 else None
    if not token or not _ROMAN_RE.match(token):
        return None
    total = 0
    prev = 0
    for ch in reversed(token.upper()):
        val = _ROMAN_VALUES[ch]
        total += -val if val < prev else val
        prev = val
    return total if 1 <= total <= 999 else None


def _pl_ordinal(number: int, *, feminine: bool = False) -> str:
    """Spell out a Polish ordinal number (1-999) in masculine or feminine nominative."""
    hundreds, rest = divmod(number, 100)
    parts: list[str] = []
    if hundreds:
        parts.append(_PL_ORD_HUNDREDS[hundreds] if rest == 0 else _PL_CARD_HUNDREDS[hundreds])
    if 0 < rest < 20:
        parts.append(_PL_ORD_UNITS[rest])
    elif rest >= 20:
        tens, units = divmod(rest, 10)
        parts.append(_PL_ORD_TENS[tens])
        if units:
            parts.append(_PL_ORD_UNITS[units])
    if feminine:
        # Only ordinal components inflect (cardinal hundreds stay unchanged).
        start = 1 if hundreds and rest else 0
        for i in range(start, len(parts)):
            parts[i] = "trzecia" if parts[i] == "trzeci" else parts[i][:-1] + "a"
    return " ".join(parts)


def _expand_polish_heading(segment: str) -> str:
    """Spell out Polish chapter/part numbers so TTS picks the right grammatical gender."""
    match = _PL_HEADING_NUMBER.match(segment)
    if match is None:
        return segment
    label, raw_num = match.group(1), match.group(2)
    number = _parse_heading_number(raw_num)
    if number is None:
        return segment
    feminine = label.lower() in _PL_FEMININE_HEADINGS
    return f"{label} {_pl_ordinal(number, feminine=feminine)}"


def spoken_title(title: str) -> str:
    """Turn a display title into a sentence-like string read aloud by the TTS voice."""
    sentences = []
    for segment in title.split(" - "):
        segment = _expand_polish_heading(segment.strip().rstrip("."))
        if segment:
            sentences.append(segment if segment[-1] in "?!…" else segment + ".")
    return " ".join(sentences)


def split_long_text(text: str, limit: int) -> list[str]:
    """Split ``text`` into pieces of at most ``limit`` characters.

    Prefers sentence boundaries, then word boundaries, and only cuts words as a
    last resort.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")
    pieces = []
    text = text.strip()
    while len(text) > limit:
        window = text[: limit + 1]
        cut = max((m.end() for m in _SENTENCE_END.finditer(window)), default=0)
        if cut <= 0:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        pieces.append(text)
    return pieces


def split_scenes(paragraphs: Iterable[str]) -> list[list[str]]:
    """Split paragraphs at :data:`SCENE_BREAK` sentinels into non-empty scenes."""
    scenes: list[list[str]] = [[]]
    for paragraph in paragraphs:
        if paragraph == SCENE_BREAK:
            if scenes[-1]:
                scenes.append([])
        else:
            scenes[-1].append(paragraph)
    return [scene for scene in scenes if scene]


def chunk_paragraphs(paragraphs: Iterable[str], limit: int) -> list[str]:
    """Group paragraphs into newline-separated chunks of at most ``limit`` characters."""
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if paragraph == SCENE_BREAK:
            continue
        for piece in split_long_text(paragraph, limit):
            if current and len(current) + 1 + len(piece) > limit:
                chunks.append(current)
                current = ""
            current = f"{current}\n{piece}" if current else piece
    if current:
        chunks.append(current)
    return chunks


def safe_filename(name: str, fallback: str = "untitled") -> str:
    """Return ``name`` stripped of characters that are invalid in file names."""
    name = _FORBIDDEN_FILENAME_CHARS.sub("", name).replace("...", "").replace("…", "")
    name = normalize_whitespace(name)[:_MAX_FILENAME_LENGTH].strip(" .")
    return name or fallback


def parse_selection(spec: str) -> set[int]:
    """Parse a selection such as ``"1,3-5"`` into ``{1, 3, 4, 5}``."""
    selected: set[int] = set()
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        start, sep, end = item.partition("-")
        try:
            first = int(start)
            last = int(end) if sep else first
        except ValueError:
            raise ValueError(f"invalid chapter selection: {item!r}") from None
        if first < 0 or last < first:
            raise ValueError(f"invalid chapter range: {item!r}")
        selected.update(range(first, last + 1))
    if not selected:
        raise ValueError("chapter selection is empty")
    return selected
