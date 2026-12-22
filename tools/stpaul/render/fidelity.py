"""Do the finished sheets carry the approved words, and only those?

The renderers promise not to drop, change or add anything, and a promise
is what failed: the Family Take-Home printed without its opening
paragraph, and nothing noticed. So every build reads its own output back
and compares it with the approved piece. A difference stops the build.

Two questions are asked of each printed sheet and each page of the site.

  Lost or changed. Every block of the approved piece must stand on the
  page as one unbroken run of words. A dropped word, a changed word and a
  moved word all break the run.

  Added. Every word on the page must stand inside one of those runs or
  inside the furniture: the masthead, the labels and the shared texts
  that lesson.yml supplies.

Words and numbers are compared, not punctuation or capitals.
"""

from __future__ import annotations

import html
import re
import unicodedata
from pathlib import Path

from ..model import Lesson, Piece
from . import sheet, site
from .blocks import blocks, table_rows
from .handoff import PIECE_LABELS, intro, piece_heading

_DROP = re.compile(r"<(style|script|head|template|title|nav)\b.*?</\1>", re.S)
_INLINE = re.compile(r"</?(?:strong|em|b|i)\b[^>]*>")
_TAG = re.compile(r"<[^>]+>")
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
_HASH = re.compile(r"[0-9a-f]{64}")
_RUN = re.compile(r"_{3,}")

# Words the skeletons print that come from neither the piece nor
# lesson.yml. A new label belongs here when a renderer gains one.
LABELS = [
    "St. Paul Sunday School", "Sunday School", "Draft do not distribute",
    "The Text", "The Holy Gospel", "Hymn", "Memory Work", "The Law",
    "The Gospel", "Law and Gospel in This Text", "min", "ESV",
    "Page", "of", "Piece", "Season of",
    # The site's own chrome.
    site.PICTURE_CAPTION, site.COLORING_CAPTION, site.HOME_LABEL, site.PDF_LABEL,
    "All the pieces for this Sunday", "Add to home screen",
    "Draft proof. Not approved. Do not distribute.", "Artwork", "Source",
    "Credits",
]


def page_words(markup: str) -> list[str]:
    text = _INLINE.sub("", _DROP.sub(" ", markup))
    return _words(html.unescape(_TAG.sub(" ", text)))


def _words(text: str) -> list[str]:
    t = unicodedata.normalize("NFKC", _RUN.sub(" ", text or ""))
    t = t.replace("\u2019", "'").replace("\u2018", "'").replace("*", "")
    return _WORD.findall(t.lower())


def approved(lesson: Lesson, piece: Piece) -> list[tuple[str, list[str]]]:
    """Each approved block as (what to call it, its words)."""
    out: list[tuple[str, str]] = [("the opening", t) for t in intro(lesson, piece)]
    for s in piece.sections:
        # The design names no label for the credit line, so its heading
        # is the one thing in a piece that is not printed on a sheet.
        if s.heading.strip().lower() != "credits":
            out.append((s.heading, s.heading))
        for kind, text in blocks(s.body):
            if kind in ("rule", "write"):
                continue
            if kind == "table":
                head, rows = table_rows(text)
                out += [(s.heading, c) for r in [head, *rows] for c in r]
                continue
            step = sheet._STEP.match(text) if kind == "subhead" else None
            out.append((s.heading, step.group("text") if step else text))
    return [(where, _words(t)) for where, t in out if _words(t)]


def _strings(value) -> list[str]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return [] if value is None else [str(value)]


def furniture(lesson: Lesson, piece: Piece) -> list[list[str]]:
    m = lesson.meta
    shared = [s for k in ("title", "theme", "liturgical_day", "special_day",
                          "season", "gospel", "gospel_text", "translation",
                          "hymn", "art", "memory_verses", "copyright",
                          "law_and_gospel", "date", "date_display",
                          "attribution", "church")
              for s in _strings(m.get(k))]
    own = [site._church(lesson), piece.title, piece_heading(lesson, piece), sheet._chip_text(lesson, piece),
           PIECE_LABELS.get(piece.type, ""), *sheet._meta(lesson), sheet._season(lesson)[0],
           sheet._short_date(lesson)]
    return [w for w in (_words(html.unescape(t)) for t in [*LABELS, *own, *shared]) if w]


def _find(page: list[str | None], run: list[str], start: int = 0) -> int:
    n = len(run)
    for i in range(start, len(page) - n + 1):
        if page[i] == run[0] and page[i:i + n] == run:
            return i
    return -1


def compare(page: list[str], lesson: Lesson, piece: Piece) -> list[str]:
    """What is wrong with one page's words, or nothing."""
    left: list[str | None] = list(page)
    problems = []
    passage = _words(str(lesson.meta.get("gospel_text") or ""))

    # Longest first, so a short block cannot claim the middle of a long one.
    for where, run in sorted(approved(lesson, piece), key=lambda b: -len(b[1])):
        at = _find(left, run)
        if at >= 0:
            left[at:at + len(run)] = [None] * len(run)
            continue
        # The skeleton sets some of a piece once where the source says it
        # twice: a verse inside the passage, a label the frame prints.
        bare = [w for w in run if w != "esv"]
        if _find(page, run) >= 0 and (len(run) <= 6 or _find(passage, bare) >= 0):
            continue
        if where.lower() == "the text" and _find(["the", "text"], run) >= 0:
            continue                      # "The Text", relabelled by the frame
        problems.append(f'lost or changed in "{where}": {" ".join(run[:14])}')

    # Whatever no approved block and no furniture accounts for was added.
    covered = [w.isdigit() or _HASH.fullmatch(w) is not None for w in page]
    for run in [r for _, r in approved(lesson, piece)] + furniture(lesson, piece):
        at = _find(page, run)
        while at >= 0:
            covered[at:at + len(run)] = [True] * len(run)
            at = _find(page, run, at + 1)
    i = 0
    while i < len(page):
        if covered[i]:
            i += 1
            continue
        j = i
        while j < len(page) and not covered[j]:
            j += 1
        problems.append(f'added: {" ".join(page[i:min(j, i + 14)])}')
        i = j
    return problems


def check(lesson: Lesson, out_dir: Path, *, draft: bool = False) -> list[str]:
    """Every sheet and every site page of a build, against its piece."""
    out = []
    for piece in lesson.pieces:
        for kind, path in (
                ("sheet", out_dir / "handouts" / sheet.filename(piece, draft=draft)),
                ("site", out_dir / "site" / "pieces" / site.piece_filename(piece))):
            if not path.is_file():
                out.append(f"{kind} {piece.id}: was not written")
                continue
            found = compare(page_words(path.read_text(encoding="utf-8")), lesson, piece)
            out += [f"{kind} {piece.id}: {p}" for p in found]
    return out
