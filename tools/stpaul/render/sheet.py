"""Printed sheets, to the design system in `design_standards/`.

This replaces the DOCX and PDF renderers, which were built to
`03-Design-and-Brand-Standard.md`. That document was retired by Core
Standards §5 on September 7: "Design, typography, and layout live in the
design project, in its CLAUDE.md: palette, type scale, header and chip
anatomy, page counts, column structure, print settings, and the fit-check
procedure. None of it is restated here or in Drive. If a design fact is
needed, it is read from there, not remembered."

The old renderers remembered. They carried a two-family type system, a
palette, and a page geometry as Python constants, and by the time the
design project shipped, every one of those constants was wrong: the wrong
navy, two faces instead of three, a full-width navy bar where the system
has a rail, and — because Montserrat and Lora were never bundled — a PDF
set in Helvetica and Times.

So this module reads. `design_standards/tokens/*.css` is loaded off disk
and carried into the sheet unchanged, which makes §5 mechanically true
rather than a thing a renderer is trusted to honour. Change a token in
the design system and the next build prints it. There is no second copy
of the palette here, and there must not be one.

What this module owns is assembly: which approved section goes in the
rail and which in the substance column, on which of the sheet's fixed
pages. That is structure, not design, and it follows `design_standards/
CLAUDE.md`, "Structure per skeleton", which names the blocks page by
page. The one-line table in `ui_kits/handouts/README.md` summarises the
same thing and is not the same thing; building from it put three blocks
of the teacher's guide on the wrong page.

Three rules hold it honest.

  * Nothing is dropped. A section this module does not recognise flows
    into the substance column in document order rather than vanishing.
    Twelve pieces once went to print and five never reached the app;
    silence is the failure mode that costs the most to find.
  * Nothing is invented. An empty slot renders as an absent block, never
    as placeholder prose. `lesson.yml` leaves unknown fields null on
    purpose and this module keeps them null.
  * Nothing is measured. The page box is fixed and clips rather than
    reflows, and Python cannot know how tall a paragraph sets. Fit is
    checked in a browser by `tools/fit_check.py`, which fails the build
    on an overflowing page instead of letting a sheet lose its footer
    quietly.
"""

from __future__ import annotations

import html
import re
import shutil
from itertools import groupby
from datetime import date
from pathlib import Path

from ..model import REPO_ROOT, Lesson, Piece, Section, _normalize_heading
from ..scripture import (VERSE_MARK, is_excerpt, parse_exact_reference,
                         words)
from .blocks import blocks, lines, table_rows
from .handoff import intro, nursery_is_split, piece_heading

DESIGN_ROOT = REPO_ROOT / "design_standards"
TOKEN_DIR = DESIGN_ROOT / "tokens"
FONT_DIR = DESIGN_ROOT / "assets" / "fonts"
LOGO = DESIGN_ROOT / "assets" / "stpaul-logo.png"
# The St. Paul Brand Standards on paper, from the first Sunday of 2027.
# Earlier Sundays keep the look they were approved and printed in.
THEME_FROM = date(2027, 1, 3)

# Written once per build and linked by every sheet, rather than inlined
# into each of twelve files. The whole output directory is zipped by
# package.py, so a volunteer still gets one thing to open.
ASSET_DIR = "_assets"
STYLESHEET_NAME = "sheet.css"

# The only colour this module names. It is the desk a sheet sits on in a
# browser, never printed and not part of the palette, and it is the value
# design_standards/ui_kits/handouts/index.html uses for the same job.
# Every other colour on a sheet comes from the tokens, and a test holds
# this module to that: a palette remembered here is a palette that drifts.
SCREEN_BACKDROP = "#e8e6e0"

# design_standards/CLAUDE.md, "The 12 pieces": the chip is the piece's
# identity, and Nursery carries its age range where the others carry a
# level. Built from the labels handoff.py already defines so the two
# cannot drift.
NURSERY_CHIP = "Nursery Notes · Birth–3"
# After the split, 06-Piece-Specifications §1.
NURSERY_1_CHIP = "Nursery 1 · Birth to 2"
NURSERY_2_CHIP = "Nursery 2 · Age 3"


# ---------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*([^*]+?)\*(?!\*)")

# Underscores typed as a line to write an answer on.
_BLANK = re.compile(r"_{3,}")
# At the end of a line and this long, it is a ruled line of its own. A
# shorter run, or one with words after it, is a blank inside a sentence.
_WRITE_RULE = re.compile(r"_{25,}\s*$")

# "1 · The gathering (5 min)" — the lesson steps carry their own number
# and duration, and the design system sets both in a minute column to the
# left of the step. Parsed rather than re-typed: the text is approved and
# the renderer may not restate it.
_STEP = re.compile(r"^\s*(?P<n>\d+)\s*[·.\-]\s*(?P<text>.*?)\s*"
                   r"(?:\((?P<minutes>\d+)\s*min\)\s*)?$")


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _inline(text: str) -> str:
    """Markdown's two inline markers, and nothing else.

    The approved text uses `**` and `*` and no other markup. Anything
    further would be this renderer deciding how a sentence should read.
    """
    out = _esc(text)
    out = _BOLD.sub(r"<strong>\1</strong>", out)
    out = _ITALIC.sub(r"<em>\1</em>", out)
    out = _BLANK.sub(
        lambda m: f'<span class="blank" style="width: {len(m.group()) * 0.5:g}em;"></span>',
        out)
    # A wide gap sets choices apart ("Circle one: THIS   THAT"). It is kept,
    # and a choice is not broken across lines.
    first, *more = re.split(r"(?<=\S) {3,}(?=\S)", out)
    if not more or any(t.count("<") != t.count(">") or "<strong>" in t or "<em>" in t
                       for t in (first, *more)):
        return out
    return first + "".join(f' <span class="choice">{t}</span>' for t in more)


def _broken(text: str) -> str:
    """One block's text, on the lines the author wrote it on."""
    return "<br>".join(_inline(line) for line in lines(text))


def _copy(text: str, *, attr: str = "") -> str:
    """One paragraph, with any ruled answer lines drawn under their words."""
    out: list[str] = []
    held: list[str] = []
    bare = _WRITE_RULE.sub("", text.strip()).strip()
    if not attr and re.fullmatch(r"\*\*[^*]+\*\*", bare):
        attr = ' class="lead"'          # a question, with its answer under it

    def flush() -> None:
        if held:
            out.append(f"<p{attr}>{'<br>'.join(held)}</p>")
            held.clear()

    for line in lines(text):
        ruled = _WRITE_RULE.search(line)
        lead = _WRITE_RULE.sub("", line)
        if lead.strip():
            held.append(_inline(lead.strip()))
        if ruled:
            flush()
            # A rule typed at full width asks for a sentence; a shorter
            # one asks for a phrase.
            out.append(_lines(2 if len(ruled.group().strip()) >= 45 else 1))
    flush()
    return "".join(out)


# ---------------------------------------------------------------------
# What a paragraph is
#
# design_standards/CLAUDE.md gives each of these its own setting: prayers
# and the Benediction in the tint panel, a verse and a child's question in
# the display face, a stanza on its own lines beside its number. The
# approved text says which is which by the way it opens or closes, and
# that mark is all that is read here. A paragraph none of these know is
# set as a paragraph.
# ---------------------------------------------------------------------

_PRAYER = re.compile(r"^\*\*(The (?:Opening|Closing) Prayer)\.?\*\*\s+(?P<text>.+)$", re.S)
_BENEDICTION = re.compile(r"^(?P<lead>[^“”]*Apostolic Benediction:)\s+(?P<text>“.+”)$", re.S)
_VERSE = re.compile(r"^(?:\*\*(?P<label>Memory Work)\.?\*\*\s+)?"
                    r"(?P<verse>[^*]{12,}?)\s+\((?P<ref>[^()]+)\)$", re.S)
_ASKED = re.compile(r"^\*\*(?P<q>“[^*]*(?:”|\?))\*\*\s+(?P<a>.+)$", re.S)
_CUE = re.compile(r"^(?P<say>[^*]+?)\s+\*(?P<cue>\([^*]+\))\*$", re.S)
_STANZA = re.compile(r"^(\d+)\s+(?=\D)")
_NUMBERED = re.compile(r"^(\d+)\.\s+(.+)$")


def _reference(text: str) -> str:
    """"1 John 1:9 ESV", when that is all the text is. Otherwise nothing."""
    bare = re.sub(r"\s*\(?\b(?:ESV|NKJV)\)?\s*$", "", text.strip())
    return text.strip() if bare != text.strip() and parse_exact_reference(bare) else ""


def _said(verse: str, ref: str, label: str = "") -> str:
    """A verse on its own: the display face, its reference beneath."""
    head = f'<h3 class="lbl">{label}</h3>' if label else ""
    return (f'<div class="said">{head}<p class="verse">{verse}</p>'
            f'<p class="ref">{ref}</p></div>')


def _is_cue(kind: str, text: str) -> bool:
    return kind == "body" and _CUE.match(text) is not None


def _set(text: str) -> str:
    """One body paragraph, in the component the design system has for it."""
    m = _PRAYER.match(text)
    if m:
        return _tint([(_inline(m.group(1)), f'<p>{_broken(m.group("text"))}</p>')])
    m = _BENEDICTION.match(text)
    if m:
        return (f'<p>{_inline(m.group("lead"))}</p>'
                f'<div class="tint"><p>{_broken(m.group("text"))}</p></div>')
    m = _VERSE.match(text)
    if m and _reference(m.group("ref")):
        return _said(_broken(m.group("verse")), _esc(m.group("ref")), m.group("label") or "")
    m = _ASKED.match(text)
    if m:
        return (f'<div class="qa"><p class="lead">{_inline(m.group("q"))}</p>'
                f'<p>{_broken(m.group("a"))}</p></div>')
    m = _CUE.match(text)
    if m:
        return (f'<p class="say">{_broken(m.group("say"))} '
                f'<em class="cue">{_inline(m.group("cue"))}</em></p>')
    found = lines(text)
    if len(found) >= 4 and _STANZA.match(found[0]) and not any(
            _STANZA.match(l) or _NUMBERED.match(l) for l in found[1:]):
        n = _STANZA.match(found[0]).group(1)
        sung = [_STANZA.sub("", found[0]), *found[1:]]
        return (f'<div class="stanza"><span class="n">{n}</span><p>'
                + "".join(f"<span>{_inline(l)}</span> " for l in sung) + "</p></div>")
    if len(found) >= 2 and all(_NUMBERED.match(l) for l in found):
        return '<ol class="numbered">' + "".join(
            f'<li><span class="n">{m.group(1)}</span> <span>{_inline(m.group(2))}</span></li>'
            for m in map(_NUMBERED.match, found)) + "</ol>"
    return _copy(text)


def _table(text: str) -> str:
    head, rows = table_rows(text)
    top = ("<tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr>"
           if head else "")
    return '<table class="grid">' + top + "".join(
        "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>"
        for r in rows) + "</table>"


def _paragraphs(body: str, *, cls: str = "", ticks: bool = False) -> str:
    """A section body as flowing print blocks, sharing the one parser.

    `blocks()` is the single reading of a section body. Print and the app
    disagreeing about whether a line is a bullet is exactly the drift
    that module exists to prevent, so this renderer asks it rather than
    reading the Markdown itself.
    """
    attr = f' class="{cls}"' if cls else ""
    out: list[str] = []
    items: list[str] = []

    def flush() -> None:
        if items:
            # A box to tick is for what a teacher gathers. Any other list
            # is a list.
            mark = ('<span class="tick"></span>' if ticks
                    else '<span class="dot">\u2022</span>')
            out.append('<ul class="ticks">' + "".join(
                f"<li>{mark}<span>{i}</span></li>" for i in items) + "</ul>")
            items.clear()

    found = [(k, t) for k, t in blocks(body) if k != "rule"]
    for i, (kind, text) in enumerate(found):
        if kind == "bullet":
            items.append(_inline(text))
            continue
        flush()
        if kind == "subhead":
            out.append(f'<h3 class="lbl">{_inline(text)}</h3>')
        elif kind == "scripture":
            out.append(f'<p class="quote">{_broken(text)}</p>')
        elif kind == "table":
            out.append(_table(text))
        elif kind == "write":
            # A writing line is drawn rather than typed. Typed, it is one
            # unbreakable word, and it pushed a handout off the sheet.
            typed = text.splitlines()
            out.append(_lines(2 if len(typed) == 1 and len(text) >= 45 else len(typed)))
        elif (re.fullmatch(r"\*\*[^*]+\*\*", text.strip())
              and i + 1 < len(found) and found[i + 1][0] == "bullet"):
            out.append(f'<h3 class="lbl">{_inline(text.strip().strip("*").rstrip("."))}</h3>')
            ticks = True
        else:
            out.append(_copy(text, attr=attr) if attr else _set(text))
    flush()
    return "".join(out)


# ---------------------------------------------------------------------
# The stylesheet
#
# Tokens come off disk. What is added here is the part the design system
# describes as page geometry rather than as a component: the sheet, the
# rail grid, and the handful of print settings a browser needs before it
# will put ink where the design says.
# ---------------------------------------------------------------------

PRINT_CSS = """\
/* Assembled by tools/stpaul/render/sheet.py. The tokens above are
   design_standards/tokens/*.css, copied verbatim; everything below is
   page geometry and print behaviour. */

* { box-sizing: border-box; }

html, body { margin: 0; padding: 0; background: __SCREEN_BACKDROP__; }

@page { size: 8.5in 11in; margin: 0; }

/* Two fills exist in this system, the pale tint and the solid navy, and
   both are backgrounds. A browser drops backgrounds when it prints
   unless told otherwise, which would take the navy memory panel down to
   white type on white paper. */
* { -webkit-print-color-adjust: exact; print-color-adjust: exact; }

.page {
  width: var(--page-width);
  height: var(--page-height);
  background: var(--surface-page);
  font-family: var(--font-body);
  font-size: var(--size-body);
  line-height: var(--lh-body);
  color: var(--text-body);
  overflow: hidden;          /* the box clips, as the design system says */
  margin: 0 auto;
}

.inner {
  padding: var(--page-pad-top) var(--page-pad-side) var(--page-pad-foot);
  height: 100%;
  display: flex;
  flex-direction: column;
}

/* design_standards/CLAUDE.md: teacher's guide page 3 tightens. */
.page.lesson .inner {
  padding: var(--lesson-pad-top) var(--page-pad-side) var(--lesson-pad-foot);
}

@media print {
  html, body { background: var(--surface-page); }
  .page { page-break-after: always; break-after: page; margin: 0; }
  .page:last-of-type { page-break-after: auto; break-after: auto; }
}

p, h1, h2, h3, ul, figure { margin: 0; }

/* The design system's own weight for a bolded lead phrase, and the only
   bold cut vendored. Left to the browser, <strong> asks for 700, which
   is not a weight this system has: it would be synthesised. */
strong { font-weight: var(--weight-strong); }

/* Every direct child of the flex column takes flex: none, or a squeezed
   multi-column block spills sideways off the sheet. */
.inner > * { flex: none; }

.stack { display: flex; flex-direction: column; gap: var(--stack-md); min-width: 0; }
.stack-lg { gap: var(--stack-lg); }
.stack-sm { gap: var(--stack-sm); }

.lbl {
  font-family: var(--font-label);
  font-size: var(--size-label);
  font-weight: var(--weight-label);
  letter-spacing: var(--track-label);
  text-transform: uppercase;
  color: var(--text-label);
  margin: 0 0 5px;
}
.rail p + .lbl { margin-top: var(--stack-md); }
.lbl.sm { font-size: var(--size-meta); }
.lbl.on-solid { color: var(--on-solid-label); }
.lbl.law { color: var(--rule-law); }

.chip {
  display: inline-block;
  background: var(--surface-solid);
  color: var(--on-solid);
  padding: var(--chip-pad);
  font-family: var(--font-label);
  font-size: var(--size-chip);
  font-weight: var(--weight-chip);
  letter-spacing: var(--track-label);
  text-transform: uppercase;
}
.chip.sm { padding: var(--chip-pad-sm); font-size: var(--size-chip-sm); }

.masthead {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: end;
  gap: 24px;
  border-bottom: var(--rule-heavy) solid var(--border-masthead);
  padding-bottom: 9px;
  margin-bottom: 12px;
}
.wordmark {
  display: flex;
  align-items: flex-end;
  gap: 11px;
  margin-bottom: 8px;
}
.wordmark img { display: block; width: var(--logo-width); height: auto; }
.wordmark span {
  font-family: var(--font-label);
  font-size: 13px;
  font-weight: var(--weight-chip);
  letter-spacing: var(--track-wordmark);
  text-transform: uppercase;
  color: var(--text-display);
  padding-bottom: 1px;
}
.masthead h1 {
  font-family: var(--font-display);
  font-size: var(--size-h1);
  font-weight: 400;
  line-height: var(--lh-display);
  letter-spacing: -0.01em;
  color: var(--text-display);
}
.meta {
  text-align: right;
  font-family: var(--font-label);
  font-size: var(--size-meta);
  font-weight: var(--weight-label);
  line-height: var(--lh-meta);
  letter-spacing: var(--track-meta);
  text-transform: uppercase;
  color: var(--text-meta);
}

.running {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 20px;
  border-bottom: var(--rule-medium) solid var(--border-masthead);
  padding-bottom: 8px;
  margin-bottom: 12px;
}
.running .who { display: flex; align-items: center; gap: 10px; white-space: nowrap; }
.running .who > span:first-child {
  font-family: var(--font-label);
  font-size: var(--size-chip-sm);
  font-weight: var(--weight-chip);
  letter-spacing: var(--track-wordmark);
  text-transform: uppercase;
  color: var(--text-display);
}
.running .meta { line-height: 1.4; white-space: nowrap; }
.meta b { font-weight: var(--weight-chip); color: var(--text-display); }

.theme {
  font-family: var(--font-display);
  font-style: italic;
  font-size: var(--size-theme);
  line-height: var(--lh-theme);
  color: var(--text-label);
  margin-bottom: 12px;
}
.theme .question {
  color: var(--text-meta);
  font-style: normal;
  font-size: var(--size-body-sm);
  font-family: var(--font-body);
}

/* The rail and the substance. minmax(0, …) is load-bearing: a bare
   2.05fr lets a multi-column Gospel block overflow the sheet sideways. */
.frame {
  display: grid;
  grid-template-columns: var(--grid-rail);
  gap: var(--grid-gutter);
  flex: none;
}
/* The family take-home is the exception: no rail, flowing bands. */
.frame.one { grid-template-columns: 1fr; }

.rail {
  border-right: var(--rule-hair) solid var(--border-hairline);
  padding-right: var(--rail-pad);
  display: flex;
  flex-direction: column;
  gap: var(--stack-md);
  min-width: 0;
}
.rail p, .rail li { font-size: var(--size-scripture-sm); line-height: var(--lh-body); }
.rail > * { flex: none; }

/* Paragraphs in one section stand apart, at the smallest step the system
   has. Without it a question and the next one read as a single block. */
.stack p + p, .rail p + p, .stack p + .ticks, .stack .ticks + p,
.stack p + .lines, .stack .lines + p, .stack .grid + p, .stack p + .grid { margin-top: var(--stack-xs); }
.stack > p + p, .stack p.lead + p { margin-top: 0; }
.inner > .stack + .stack, .inner > .stack + .frame, .inner > .frame + .stack { margin-top: var(--stack-lg); }

/* A section's title, in the display face. The small blue label is for the
   rail, the panels and the reference matter. */
.ttl {
  font-family: var(--font-display);
  font-size: var(--size-title-tight);
  font-weight: 400;
  line-height: var(--lh-title);
  color: var(--text-display);
  margin: 0 0 var(--stack-xs);
}
.stack p { font-size: var(--size-body-lead); }
.stack .fine p, .stack .bands p, .stack .cols p { font-size: var(--size-body-sm); line-height: var(--lh-body-tight); }
.stack .fine p { font-size: var(--size-scripture-sm); }

/* Long prose in two even columns with a hairline between. */
.cols {
  column-count: 2;
  column-gap: var(--grid-gutter);
  column-rule: var(--rule-hair) solid var(--border-hairline-soft);
}
.stack .cols > * { margin: 0 0 var(--stack-xs); }
.cols .qa, .cols li, .cols .stanza, .cols .said, .cols .tint { break-inside: avoid; }
.cols .lead { break-after: avoid; }
.stack .cols p.lead { margin-bottom: 1px; }
.cols p { orphans: 2; widows: 2; }

/* A question, in the display face, with its answer under it. */
.stack p.lead, .stack .qa p.lead, .stack .cols p.lead, .stack .bands p.lead {
  font-family: var(--font-display);
  font-size: var(--size-prompt);
  line-height: var(--lh-quote);
  color: var(--text-display);
}
.lead strong { font-weight: 400; }
.qa + .qa, .stack p + .qa { margin-top: var(--stack-sm); }
.stack .qa p + p { margin-top: 1px; }

/* A verse to say, and its reference. */
.said + *, * + .said { margin-top: var(--stack-sm); }
.stack .said .verse, .rail .said .verse {
  font-family: var(--font-display);
  font-size: var(--size-quote);
  line-height: var(--lh-quote);
  color: var(--text-display);
  margin: 0;
}
.rail .said .verse { font-size: var(--size-prompt); }
.stack .said .ref, .rail .said .ref {
  font-family: var(--font-label);
  font-size: var(--size-meta);
  letter-spacing: var(--track-meta);
  text-transform: uppercase;
  color: var(--text-meta);
  margin: 2px 0 0;
}

/* A line of the story, and the motion that goes with it. */
.stack p.say { font-family: var(--font-display); font-size: var(--size-quote); line-height: var(--lh-quote); color: var(--text-display); }
.stack p + p.say { margin-top: var(--stack-sm); }
.say .cue { font-family: var(--font-body); font-size: var(--size-scripture-sm); color: var(--text-meta); }
.stack .tint p + p.say { margin-top: 0; }
.tint p.say { font-family: var(--font-body); font-size: var(--size-body-sm); color: var(--text-body); line-height: var(--lh-body-tight); }

/* The stanza: its number in the margin, a turned line set in. */
.stanza { display: grid; grid-template-columns: 16px minmax(0, 1fr); margin: var(--stack-sm) 0; }
.stanza .n, .numbered .n { font-family: var(--font-label); font-size: var(--size-verse-number); font-weight: var(--weight-chip); color: var(--text-label); padding-top: 3px; }
.stanza p span { display: block; padding-left: 10px; text-indent: -10px; }
.stack .stanza p, .rail .stanza p { font-size: var(--size-scripture-sm); line-height: var(--lh-body-tight); }
.numbered { list-style: none; padding: 0; display: grid; gap: var(--stack-xs); margin: var(--stack-sm) 0; }
.numbered li { display: grid; grid-template-columns: 18px minmax(0, 1fr); font-size: var(--size-body-lead); line-height: var(--lh-body-tight); }

.draw { border: var(--rule-hair) solid var(--border-hairline); height: calc(2 * var(--artwork-height)); margin: var(--stack-sm) 0; }

/* The layout pass sets a piece this way when doing so saves a sheet. The
   type is the same size; the space is the system's own tighter measure. */
.page.tight .inner { padding: var(--lesson-pad-top) var(--page-pad-side) var(--lesson-pad-foot); }
.page.tight, .page.tight .step .what p, .page.tight .rail p, .page.tight .quote { line-height: var(--lh-body-tight); }
.page.tight .masthead, .page.tight .theme { margin-bottom: var(--stack-xs); }
/* The second page of a handout that runs long: the rail across the top, the
   activities side by side under it. */
.frame.abreast { display: block; }
.frame.abreast > .rail {
  flex-direction: row;
  gap: var(--grid-gutter);
  border-right: 0;
  border-bottom: var(--rule-hair) solid var(--border-hairline);
  padding: 0 0 var(--stack-sm);
  margin-bottom: var(--stack-sm);
}
.frame.abreast > .rail > * { flex: 1 1 0; min-width: 0; }
.frame.abreast > .rail > :first-child:not(.navy):not(:last-child) { flex-grow: 4; }
.page.tight .frame.abreast > .rail { padding-bottom: var(--stack-xs); margin-bottom: var(--stack-xs); }
.page.tight .frame.abreast > .stack > * + * { margin-top: var(--stack-xs); }
.frame.abreast > .stack {
  display: block;
  column-count: 2;
  column-gap: var(--grid-gutter);
  column-rule: var(--rule-hair) solid var(--border-hairline-soft);
}
.frame.abreast > .stack > * + * { margin-top: var(--stack-sm); }
.frame.abreast .ttl, .frame.abreast .said, .frame.abreast p.lead, .frame.abreast p:has(+ .lines) { break-after: avoid; }
.frame.abreast .said, .frame.abreast .lines, .frame.abreast .draw, .frame.abreast .grid, .frame.abreast p { break-inside: avoid; }

.page.tight .lines .more { display: none; }
.page.tight .lines { margin-bottom: var(--stack-xs); }
.page.tight .lines span { height: calc(var(--writing-height) + var(--stack-xs)); }
.page.tight .stack-lg, .page.tight .stack { row-gap: var(--stack-xs); }
.page.tight .ttl { margin-bottom: 2px; }
.page.tight .step { padding-top: 4px; }
.page.tight .step .what > * + *, .page.tight .stack p + p, .page.tight .after-panel > * + * { margin-top: 3px; }
.page.tight .said + *, .page.tight * + .said, .page.tight .qa + .qa { margin-top: var(--stack-xs); }
.page.tight .tint { padding-top: var(--stack-xs); padding-bottom: var(--stack-xs); gap: 3px; }

.quote { font-size: var(--size-scripture); line-height: var(--lh-scripture); }

/* Last line of defence for the sheet's width. Nothing in the copy should
   be an unbreakable forty-character token, but a reference, a URL or a
   typed rule would be, and the cost of one is a column off the page. */
.stack p, .rail p, .bands p, .step p { overflow-wrap: break-word; }

.scripture {
  column-count: 2;
  column-gap: var(--grid-gutter);
  column-rule: var(--rule-hair) solid var(--border-hairline-soft);
  font-size: var(--size-scripture);
  line-height: var(--lh-scripture);
}
.scripture.one { column-count: 1; }
.scripture sup {
  font-family: var(--font-label);
  font-size: var(--size-verse-number);
  color: var(--verse-number);
  vertical-align: super;
  line-height: 0;
}

/* minmax(0, …) on every track, for the reason geometry.css records about
   the rail: a bare 1fr takes min-width: auto, so one long word or a
   multi-column child pushes the whole grid off the side of the sheet.
   Measured: a student handout ran 139px wide before this. */
.pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; }
.pair > div { padding-top: 7px; }
.pair > .law { border-top: var(--rule-heavy) solid var(--rule-law); }
.pair > .gospel { border-top: var(--rule-heavy) solid var(--rule-gospel); }
.stack .pair p { font-size: var(--size-body-sm); line-height: var(--lh-scripture); }

.tint {
  background: var(--surface-tint);
  padding: var(--tint-pad);
  display: grid;
  gap: 5px;
}
.stack .tint p, .step .what .tint p { font-size: var(--size-body-sm); line-height: var(--lh-body-tight); }
.rail .tint p { font-size: var(--size-scripture-sm); line-height: var(--lh-body-tight); }

.navy {
  background: var(--surface-solid);
  color: var(--on-solid);
  padding: var(--panel-pad);
}
.navy .verse {
  font-family: var(--font-display);
  font-size: var(--size-panel-verse);
  line-height: var(--lh-quote);
}
.navy .ref {
  margin-top: 4px;
  font-family: var(--font-label);
  font-size: var(--size-meta);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--on-solid-label);
}
.stack .navy p, .rail .navy p { color: var(--on-solid); }
.stack .navy .verse { font-size: var(--size-panel-verse); }
.rail .navy .verse { font-size: var(--size-quote); line-height: var(--lh-quote); }
.stack .navy .ref, .rail .navy .ref { font-size: var(--size-meta); color: var(--on-solid-label); }
.navy .ref + .verse { margin-top: var(--stack-sm); }
.navy .told { margin-top: var(--stack-sm); }
.rail .navy .told { font-size: var(--size-scripture-sm); }

/* Prose that followed the verse in the same approved section. It is not
   part of the panel and does not take its fill. */
.after-panel { margin-top: var(--stack-sm); display: grid; gap: var(--stack-xs); }

.step {
  display: grid;
  grid-template-columns: var(--step-minute-col) minmax(0, 1fr);
  gap: var(--step-gutter);
  align-items: start;
  border-top: var(--rule-hair) solid var(--border-hairline-soft);
  padding-top: 6px;
}
.step .when {
  font-family: var(--font-label);
  font-size: var(--size-label);
  font-weight: var(--weight-label);
  letter-spacing: var(--track-meta);
  text-transform: uppercase;
  color: var(--text-label);
}
.step .what p { font-size: var(--size-body-lead); line-height: var(--lh-body-tight); }
.step .what > * + * { margin-top: 6px; }

/* The design system sets its checkbox and season marker in two Unicode
   characters, U+25A1 and U+25A0. Neither is in the Latin cuts of any of
   the three families, so both fall through to whatever symbol font the
   machine happens to have: a different square on the runner than on the
   designer's desk, or a missing-glyph box. Drawn here instead, at the
   same size and colour, so the sheet prints the same everywhere. */
.ticks { list-style: none; padding: 0; display: grid; gap: 4px; }
.ticks li {
  display: flex;
  gap: 8px;
  align-items: baseline;
  font-size: var(--size-body-sm);
  line-height: var(--lh-body-tight);
}
.tick {
  flex: none;
  width: 8px;
  height: 8px;
  border: 1px solid var(--checkbox);
  transform: translateY(-1px);
}
.dot { flex: none; color: var(--text-label); }
.season-mark {
  display: inline-block;
  width: 7px;
  height: 7px;
  background: currentColor;
}

.art { display: flex; flex-direction: column; gap: 4px; height: var(--artwork-height); }
.art .plate {
  width: 100%;
  flex: 1;
  min-height: 0;
  object-fit: cover;
  object-position: 50% 22%;
  border: var(--rule-hair) solid var(--border-hairline);
  background: var(--surface-tint);
  display: block;
}
.art figcaption {
  font-family: var(--font-label);
  font-size: var(--size-art-credit);
  line-height: 1.4;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--text-meta);
}

.bands { display: grid; gap: var(--stack-lg); }
.bands.two { column-gap: var(--grid-gutter); grid-template-columns: repeat(2, minmax(0, 1fr)); }
.bands.three { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.bands > * { min-width: 0; }
.bands.ruled { gap: 0; }
.bands.ruled > * { padding-right: 20px; }
.bands.ruled > * + * { padding: 0 0 0 20px; border-left: var(--rule-hair) solid var(--border-hairline); }

/* Room for a child's hand: the ruled height, and a step of space above. */
.lines { display: grid; margin-bottom: var(--stack-sm); }
.lines span {
  border-bottom: var(--rule-hair) solid var(--rule-writing);
  height: calc(var(--writing-height) + var(--stack-md));
}

.choice { white-space: nowrap; margin-left: 2em; }
.blank {
  display: inline-block;
  max-width: 100%;
  height: 1em;
  border-bottom: var(--rule-hair) solid var(--rule-writing);
  vertical-align: baseline;
}

.grid { width: 100%; border-collapse: collapse; font-size: var(--size-body-sm); line-height: var(--lh-body-tight); }
.grid th, .grid td {
  border: var(--rule-hair) solid var(--border-hairline);
  padding: 5px 7px;
  text-align: left;
  vertical-align: top;
  height: var(--writing-height);
}

/* A sheet that is one picture and nothing else: the front of the
   Teaching Picture, and the Pre-K coloring sheet. */
.page.plate-page .inner { align-items: center; justify-content: center; }
.plate-page img { display: block; max-width: 100%; max-height: 100%; width: 100%; height: 100%; object-fit: contain; }
.plate-page.turned img {
  flex: none;
  max-width: none;
  max-height: none;
  width: calc(var(--page-height) - var(--page-pad-top) - var(--page-pad-foot));
  height: calc(var(--page-width) - 2 * var(--page-pad-side));
  transform: rotate(90deg);
}

footer.sheet {
  border-top: var(--rule-hair) solid var(--border-hairline);
  margin-top: auto;
  padding-top: 7px;
  display: grid;
  gap: 6px;
  font-family: var(--font-label);
  font-size: var(--size-meta);
  line-height: 1.5;
  letter-spacing: 0.06em;
  color: var(--text-meta);
}
footer.sheet .line { display: flex; justify-content: space-between; gap: 16px; text-transform: uppercase; }
footer.sheet .credit { font-size: var(--size-credit); letter-spacing: var(--track-credit); }

/* A proof is watermarked so it cannot be mistaken for a releasable
   sheet. Nothing else on the page is red at this size. */
.draft-mark {
  position: absolute;
  top: 0;
  right: 0;
  background: var(--red);
  color: var(--on-solid);
  font-family: var(--font-label);
  font-size: var(--size-chip-sm);
  font-weight: var(--weight-chip);
  letter-spacing: var(--track-label);
  text-transform: uppercase;
  padding: var(--chip-pad-sm);
}
.page { position: relative; }
"""


def _themed(lesson: Lesson) -> bool:
    return lesson.date >= THEME_FROM


def stylesheet(themed: bool = False) -> str:
    """The design system's tokens, then this renderer's page geometry.

    Read in the order `design_standards/styles.css` imports them, so a
    sheet cascades the way the design project's own pages do. fonts.css
    is rewritten to point one directory up at `assets/fonts/`; the sheets
    sit one directory up from their own font copies too, so the same
    relative paths resolve.
    """
    parts = []
    for name in ("fonts.css", "colors.css", "typography.css", "geometry.css"):
        parts.append(f"/* --- design_standards/tokens/{name} --- */")
        parts.append((TOKEN_DIR / name).read_text(encoding="utf-8").strip())
    # A token rather than %-formatting: the CSS is full of "100%".
    parts.append(PRINT_CSS.replace("__SCREEN_BACKDROP__", SCREEN_BACKDROP))
    if themed:
        parts.append("/* --- design_standards/tokens/stpaul.css --- */")
        parts.append((TOKEN_DIR / "stpaul.css").read_text(encoding="utf-8").strip())
    return "\n\n".join(parts) + "\n"


def write_assets(out_dir: Path, lesson: Lesson | None = None) -> list[Path]:
    """Copy the stylesheet, the faces, the mark and the week's plate.

    Everything a sheet needs sits beside it, so the built directory
    prints on a machine with no network and no fonts installed. That is
    the whole reason the faces were vendored.
    """
    assets = out_dir / ASSET_DIR
    themed = lesson is not None and _themed(lesson)
    (assets / "assets" / "fonts").mkdir(parents=True, exist_ok=True)
    (assets / "tokens").mkdir(parents=True, exist_ok=True)
    written = []

    # The stylesheet sits under tokens/ and the faces under assets/fonts/,
    # mirroring design_standards/ exactly. That is not tidiness: fonts.css
    # carries `url('../assets/fonts/…')`, and those bytes are copied
    # unchanged, so the only layout in which they resolve is the one they
    # were written for. Flattening this puts the sheets back in Georgia
    # and Segoe UI without a word of warning from the browser.
    css = assets / "tokens" / STYLESHEET_NAME
    css.write_text(stylesheet(themed), encoding="utf-8", newline="\n")
    written.append(css)

    for face in sorted(FONT_DIR.glob("*.woff2")):
        target = assets / "assets" / "fonts" / face.name
        shutil.copyfile(face, target)
        written.append(target)

    if LOGO.exists():
        target = assets / "assets" / LOGO.name
        shutil.copyfile(LOGO, target)
        written.append(target)

    if lesson is not None:
        for plate in (_plate_file(lesson), _plate_file(lesson, "craft_art"),
                      _plate_file(lesson, "map")):
            if plate is None:
                continue
            (assets / "art").mkdir(parents=True, exist_ok=True)
            target = assets / "art" / plate.name
            shutil.copyfile(plate, target)
            written.append(target)
    return written


# ---------------------------------------------------------------------
# Components
#
# One function per component in design_standards/components/, same names,
# same markup. They take strings that are already escaped.
# ---------------------------------------------------------------------

def _chip(text: str, *, small: bool = False) -> str:
    cls = "chip sm" if small else "chip"
    return f'<span class="{cls}">{text}</span>'


def _section_label(text: str, *, tone: str = "blue", small: bool = False) -> str:
    cls = "lbl"
    if small:
        cls += " sm"
    if tone == "onSolid":
        cls += " on-solid"
    elif tone == "law":
        cls += " law"
    return f'<h2 class="{cls}">{text}</h2>'


def _masthead(*, chip: str, title: str, date: str, occasion: str,
              reference: str, season: str, season_var: str | None,
              number: str = "", theme: str = "") -> str:
    mark = ""
    if season and season_var:
        mark = (f'<span class="season-mark" style="color: var({season_var});"></span> '
                f'Season of {season}')
    lines = "<br>".join(x for x in (f"<b>{number}</b>" if number else "", date, occasion, reference) if x)
    if mark:
        lines = f"{lines}<br>{mark}" if lines else mark
    # design_standards/readme.md: "Never draw, reconstruct, or approximate
    # the church's mark. If the file is unavailable, set the church name in
    # plain type."
    img = (f'<img src="{ASSET_DIR}/assets/{LOGO.name}" alt="St. Paul Lutheran Church">'
           if LOGO.exists() else '')
    return (
        '<header class="masthead"><div>'
        f'<div class="wordmark">{img}<span>Sunday School</span></div>'
        f'<div style="margin-bottom: 8px;">{_chip(chip)}</div>'
        f"<h1>{title}</h1>{theme}"
        "</div>"
        f'<p class="meta">{lines}</p>'
        "</header>"
    )


def _running_header(chip: str, right: str) -> str:
    return (
        '<header class="running">'
        f'<div class="who"><span>St. Paul Sunday School</span>{_chip(chip, small=True)}</div>'
        f'<p class="meta">{right}</p>'
        "</header>"
    )


def _title_line(text: str) -> str:
    """A section's title in the substance column."""
    return f'<h2 class="ttl">{text}</h2>'


def _theme_line(theme: str, level_question: str = "") -> str:
    if not theme:
        return ""
    q = f' <span class="question">{level_question}</span>' if level_question else ""
    return f'<p class="theme">{theme}{q}</p>'


def _tint(items: list[tuple[str, str]]) -> str:
    if not items:
        return ""
    inner = "".join(
        f'<div>{_section_label(label, small=True)}{body}</div>'
        for label, body in items if body
    )
    return f'<div class="tint">{inner}</div>' if inner else ""


def _navy(label: str, verse: str, ref: str = "") -> str:
    if not verse:
        return ""
    tail = f'<p class="ref">{ref}</p>' if ref else ""
    return (f'<div class="navy">{_section_label(label, tone="onSolid")}'
            f'<p class="verse">{verse}</p>{tail}</div>')


def _pair(law: str, gospel: str) -> str:
    if not (law or gospel):
        return ""
    return (
        '<div class="pair">'
        f'<div class="law">{_section_label("The Law", tone="law", small=True)}<p>{law}</p></div>'
        f'<div class="gospel">{_section_label("The Gospel", small=True)}<p>{gospel}</p></div>'
        "</div>"
    )


def _artwork(src: str | None, credit: str) -> str:
    """The panel stands whether or not the plate is there.

    design_standards/readme.md: "an absent image leaves the panel empty."
    A drawn substitute is not an option and neither is dropping the
    panel, which would reflow the rail and change where the footer sits.
    """
    plate = (f'<img class="plate" src="{src}" alt="{credit}">' if src
             else '<div class="plate"></div>')
    cap = f"<figcaption>{credit}</figcaption>" if credit else ""
    return f'<figure class="art">{plate}{cap}</figure>'


def _scripture(text: str, *, columns: int = 2) -> str:
    """Verse-numbered Gospel, set in the publisher's own words.

    Verse numbers come marked in the approved text the way the publisher
    sends them, and `scripture.VERSE_MARK` is the one reading of that
    mark. They are set in the label face and the one red the system
    allows for them; nothing else here touches the text. The Voice Guide
    does not read a verse, and neither does this.
    """
    if not text:
        return ""
    mark = re.compile(VERSE_MARK.pattern + r"\s*")
    marked = "".join("<p>" + mark.sub(r"<sup>\1</sup> ", _esc(t.strip())) + "</p>"
                     for t in re.split(r"\n\s*\n", text) if t.strip())
    cls = "scripture" if columns == 2 else "scripture one"
    return f'<div class="{cls}">{marked}</div>'


def _number_verses(text: str, reference: str) -> str:
    """Mark the publisher's verse numbers, `[20]`, when they come bare.

    The fetched text carries its numbers in the running prose. Which
    numbers they are is known from the reference, so they are looked for
    in order, and unless every one is found where it should be the text
    is left exactly as it came.
    """
    m = re.search(r":(\d+)\s*[-–]\s*(\d+)\s*$", reference or "")
    if not m or VERSE_MARK.search(text):
        return text
    out, at = [], 0
    for n in range(int(m.group(1)), int(m.group(2)) + 1):
        hit = re.compile(rf"(?:(?<=\s)|^){n}\s+(?=\D)").search(text, at)
        if not hit:
            return text
        out += [text[at:hit.start()], f"[{n}]"]
        at = hit.end()
    return "".join(out) + text[at:]


def _lines(count: int) -> str:
    # The second line of a pair is a courtesy the layout pass may take back
    # when it is all that sends a handout onto another sheet.
    more = '<span class="more"></span>' if count == 2 else "<span></span>" * (count - 1)
    return f'<div class="lines"><span></span>{more}</div>'


def _footer(left: str, right: str, credit: list[str] | None = None) -> str:
    """design_standards/CLAUDE.md, "Footers".

    "Montserrat 9px uppercase, hairline rule above, pinned to the foot of
    the sheet: piece and date left, 'Page n of m' right. The ESV /
    hymn-license / authorship credit line appears once per document, in
    8.5px sentence case under the running line."

    Once per document is why the credit is passed in rather than built
    here: only the last page gets it.
    """
    tail = "".join(f'<p class="credit">{c}</p>' for c in (credit or []) if c)
    return (f'<footer class="sheet"><div class="line"><span>{left}</span>'
            f"<span>{right}</span></div>{tail}</footer>")


# ---------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------

def _page(inner: str, *, lesson_padding: bool = False, draft: bool = False) -> str:
    cls = "page lesson" if lesson_padding else "page"
    mark = '<span class="draft-mark">Draft · do not distribute</span>' if draft else ""
    return f'<section class="{cls}">{mark}<div class="inner">{inner}</div></section>'


def _plate_page(name: str, alt: str, *, draft: bool = False) -> str:
    """One picture, as large as the sheet allows, and nothing else."""
    mark = '<span class="draft-mark">Draft · do not distribute</span>' if draft else ""
    return (f'<section class="page plate-page">{mark}<div class="inner">'
            f'<img src="{ASSET_DIR}/art/{name}" alt="{alt}"></div></section>')


def _paginate(parts: list[tuple[str, bool]], *, chip: str, date: str,
              credit: list[str], draft: bool) -> list[str]:
    """Stamp the footers, once the page count is known.

    A skeleton cannot write its own footers: "Page n of m" needs the
    total, and the credit line goes on the last page only. So a skeleton
    returns page bodies and this puts the feet on them.
    """
    total = len(parts)
    left = " · ".join(x for x in (chip, date) if x)
    out = []
    for i, (body, lesson_padding) in enumerate(parts, 1):
        foot = _footer(left, f"Page {i} of {total}",
                       credit if i == total else None)
        out.append(_page(body + foot, lesson_padding=lesson_padding, draft=draft))
    return out


def _intro(lesson: Lesson, piece: Piece) -> str:
    """Copy that stands above the piece's first section."""
    copy = "".join(_copy(t) for t in intro(lesson, piece))
    return f'<div class="stack opening">{copy}</div>' if copy else ""


def _credits(lesson: Lesson, piece: Piece, section: Section | None) -> list[str]:
    """The credit line, in the footer where the design system puts it.

    It was a body block, which is why a teacher's guide spent a fifth of
    a page on copyright notices set at reading size. The design gives it
    8.5px sentence case under the running line, once per document, and
    `SheetFooter` has had a slot for it all along.

    Both sources print when both exist. `lesson.yml`'s notice is the
    publisher's, per audience; the piece's Credits section is what the
    pastor approved on that sheet, and today it is the only one filled in.
    Preferring one would drop the other, and neither is this renderer's
    to drop. The heading is not printed: the design names no label for
    this line, and "Credits" is a handle in the source rather than
    something a reader needs.
    """
    out = []
    notice = _notice(lesson, piece)
    # A handout's notice is the mark "(ESV)" itself, which already stands
    # beside every quotation on it. It is not repeated alone at the foot.
    marked = any(notice.strip("() ") in s.body for s in piece.sections)
    if notice and not (len(notice.split()) == 1 and marked):
        out.append(notice)
    if section is not None:
        for kind, block in blocks(section.body):
            if kind != "rule":
                out.append(_broken(block))
    # The publisher's notice stands in lesson.yml and in the piece. The
    # same words are printed once.
    once: list[str] = []
    for text in sorted(out, key=lambda t: -len(t)):
        if not any(" ".join(words(text)) in " ".join(words(o)) for o in once):
            once.append(text)
    return [t for t in dict.fromkeys(out) if t in once]


_CREDIT = re.compile(r"\u00a9|Public domain|Used by permission|quotations are from|"
                     r"taken from the New King James", re.I)


def _split_credits(sections: list[Section]) -> list[Section]:
    """A handout's credits, taken off the end of its last section.

    A student piece has no Credits heading. Its notices follow a rule at
    the foot of the Closing, and read as part of the Closing they were set
    at reading size, often alone on a second sheet.
    """
    if not sections or any(s.heading.strip().lower() == "credits" for s in sections):
        return list(sections)
    last = sections[-1]
    parts = re.split(r"\n[ \t]*-{3,}[ \t]*\n", "\n" + last.body + "\n")
    tail = [t for k, t in blocks(parts[-1]) if k != "rule"]
    if len(parts) < 2 or not tail or not all(_CREDIT.search(t) for t in tail):
        return list(sections)
    body = "\n\n---\n\n".join(p.strip("\n") for p in parts[:-1])
    return [*sections[:-1], Section(last.heading, body),
            Section("Credits", parts[-1].strip("\n"))]


class Pool:
    """The piece's sections, handed out once each.

    A skeleton asks for the sections it knows how to place. Whatever is
    left over is not discarded: `rest()` returns it in document order and
    the skeleton flows it into the substance column. A piece that grows a
    new section prints it in a plain but correct place, rather than
    disappearing between two builds and being noticed at a print shop.
    """

    def __init__(self, piece: Piece) -> None:
        self._sections = _split_credits(piece.sections)
        self._taken: set[int] = set()

    def take(self, *names: str) -> Section | None:
        wanted = {_normalize_heading(n) for n in names}
        for i, s in enumerate(self._sections):
            if i in self._taken:
                continue
            if _normalize_heading(s.heading) in wanted:
                self._taken.add(i)
                return s
        return None

    def take_prefix(self, prefix: str) -> Section | None:
        """For a heading that carries a reference in it.

        "This Week's Hymn · LSB 578" names the hymn in the heading, so it
        cannot be matched whole; the stem is stable and the number is
        not.
        """
        want = _normalize_heading(prefix)
        for i, s in enumerate(self._sections):
            if i in self._taken:
                continue
            if _normalize_heading(s.heading).startswith(want):
                self._taken.add(i)
                return s
        return None

    def rest(self) -> list[Section]:
        out = [s for i, s in enumerate(self._sections) if i not in self._taken]
        self._taken |= set(range(len(self._sections)))
        return out


def _block(section: Section | None, *, cls: str = "", rail: bool = False,
           fine: bool = False, cols: bool = False) -> str:
    """A section under its heading.

    `rail` and `fine` take the small label, which is how the design heads
    reference matter; everything else takes the display title.
    """
    if section is None:
        return ""
    heading = _esc(section.heading)
    head = _section_label(heading) if rail or fine else _title_line(heading)
    body = _paragraphs(section.body, cls=cls,
                       ticks=_normalize_heading(section.heading) == "what you need")
    if cols and len([1 for k, _ in blocks(section.body) if k == "body"]) > 1:
        body = f'<div class="cols">{body}</div>'
    return f'<div{" class=" + chr(34) + "fine" + chr(34) if fine else ""}>{head}{body}</div>'


def _prayer(section: Section | None) -> str:
    """A prayer in the tint panel, and whatever follows it beneath."""
    if section is None:
        return ""
    found = [t for k, t in blocks(section.body) if k != "rule"]
    if not found:
        return ""
    panel = _tint([(_esc(section.heading), f"<p>{_broken(found[0])}</p>")])
    return f'<div>{panel}<div class="after-panel">{"".join(_set(t) for t in found[1:])}</div></div>'


def _flow(sections: list[Section]) -> str:
    return "".join(_block(s) for s in sections)


def _steps(section: Section | None) -> str:
    """`The Lesson`, set as the design system's numbered steps.

    Each `###` subhead is one step and carries its own number and
    minutes. A subhead that does not parse that way is still a step; it
    just has no minute column, which is better than refusing to print it.
    """
    if section is None:
        return ""

    lead: list[str] = []
    steps: list[dict] = []
    found = [(k, t) for k, t in blocks(section.body) if k != "rule"]
    for cue, run in groupby(found, key=lambda b: _is_cue(*b)):
        run = list(run)
        if cue and len(run) > 1:
            # The story a teacher tells aloud, with its motions, in one panel.
            told = '<div class="tint">' + "".join(_set(t) for _, t in run) + "</div>"
            (steps[-1]["body"] if steps else lead).append(told)
            continue
        for kind, text in run:
            if kind == "subhead":
                m = _STEP.match(text)
                minutes = m.group("minutes") if m else None
                when = "" if not m else (f'{m.group("n")} · {minutes} min' if minutes
                                         else m.group("n"))
                steps.append({"when": when, "body": [],
                              "head": _inline(m.group("text") if m else text)})
                continue
            para = _set(text) if kind == "body" else _paragraphs(
                "- " + text if kind == "bullet" else text)
            (steps[-1]["body"] if steps else lead).append(para)

    if not (lead or steps):
        return ""

    rendered = "".join(_step(s["when"], s["head"], s["body"]) for s in steps)
    heading = _title_line(_esc(section.heading))
    return f'<div class="stack stack-sm">{heading}{"".join(lead)}{rendered}</div>'


def _step(when: str, head: str, body: list[str]) -> str:
    """One step: its minutes beside it, its name opening its first line."""
    body = list(body)
    if head:
        stop = "" if head[-1] in ".?!”" else "."
        name = f"<strong>{head}{stop}</strong>"
        if body and body[0].startswith("<p>"):
            body[0] = f"<p>{name} " + body[0][3:]
        else:
            body.insert(0, f"<p>{name}</p>")
    return (f'<div class="step"><p class="when">{_esc(when)}</p>'
            f'<div class="what">{"".join(body)}</div></div>')


# ---------------------------------------------------------------------
# Shared front matter
# ---------------------------------------------------------------------

# rules.yml, locked_strings.attribution: the same split decides which
# copyright notice a sheet carries. Named here rather than inferred,
# because a piece landing on the wrong side of it prints the wrong
# publisher's notice.
TEACHER_FACING = ("teacher_guide", "nursery_notes", "family_take_home",
                  "teaching_picture")

# design_standards/tokens/colors.css carries five season tokens. Which
# season a Sunday falls in is a liturgical fact, not a design one, so
# only the seasons the day names outright are inferred here; anything
# else leaves the marker off rather than colouring the church year by
# guess.
SEASONS = {
    "trinity": ("Trinity", "--season-trinity"),
    "advent": ("Advent", "--season-violet"),
    "lent": ("Lent", "--season-violet"),
    "easter": ("Easter", "--season-gold"),
    "epiphany": ("Epiphany", "--season-blue"),
    "pentecost": ("Pentecost", "--season-red"),
    "christmas": ("Christmas", "--season-gold"),
}


def _season(lesson: Lesson) -> tuple[str, str | None]:
    explicit = lesson.meta.get("season")
    if explicit:
        name, var = SEASONS.get(str(explicit).strip().lower(), (str(explicit), None))
        return _esc(name), var
    day = str(lesson.meta.get("liturgical_day") or "").strip().lower()
    for key, (name, var) in SEASONS.items():
        if day.startswith(key):
            return _esc(name), var
    # A saint's day names no season. Christmas is the one season fixed to
    # the calendar, December 25 to January 5, so its days can be known.
    try:
        when = (lesson.date.month, lesson.date.day)
    except (AttributeError, TypeError, ValueError):
        return "", None
    if when >= (12, 25) or when <= (1, 5):
        return SEASONS["christmas"]
    return "", None


def _meta(lesson: Lesson) -> tuple[str, str, str]:
    m = lesson.meta
    shown = str(m.get("date_display") or "")
    if not shown and m.get("date"):
        d = lesson.date
        shown = f"{d:%B} {d.day}, {d.year}"
    date = _esc(shown)
    occasion = _esc(str(m.get("liturgical_day") or ""))
    reference = _esc(str(m.get("gospel") or ""))
    return date, occasion, reference


_MONTHS = ("Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.",
           "Sept.", "Oct.", "Nov.", "Dec.")


def _short_date(lesson: Lesson) -> str:
    if not lesson.meta.get("date"):
        return ""
    d = lesson.date
    return f"{_MONTHS[d.month - 1]} {d.day}, {d.year}"


def _running_meta(lesson: Lesson, piece: Piece) -> str:
    """The right of a running header: piece, date, season."""
    season, var = _season(lesson)
    mark = (f'<span class="season-mark" style="color: var({var});"></span> {season}'
            if season and var else "")
    return " · ".join(x for x in (f"Piece {piece.order:02d}", _short_date(lesson), mark) if x)


def _head(lesson: Lesson, piece: Piece) -> str:
    """The top of a piece's first sheet: masthead, Theme Line, opening copy."""
    date, occasion, reference = _meta(lesson)
    season, season_var = _season(lesson)
    themed = _themed(lesson)
    line = _theme_line(_theme(lesson))
    return "".join([
        _masthead(chip=_chip_text(lesson, piece), title=_title(lesson, piece),
                  date=date, occasion=occasion, reference=reference,
                  season=season, season_var=season_var,
                  number=f"Piece {piece.order:02d} of {len(lesson.pieces):02d}",
                  theme=line if themed else ""),
        "" if themed else line,
    ])


def _title(lesson: Lesson, piece: Piece) -> str:
    """The week's Title, carried identically on all twelve pieces.

    Core Standards section 4 locks it across the set. Until it is filled
    the piece's own h1 stands in: it is approved text, where a
    placeholder would not be.
    """
    return _esc(str(lesson.meta.get("title") or piece.title or ""))


def _chip_text(lesson: Lesson, piece: Piece) -> str:
    if piece.type == "nursery_notes":
        return _esc(NURSERY_1_CHIP if nursery_is_split(lesson) else NURSERY_CHIP)
    if piece.level == "nursery_2":
        return _esc(NURSERY_2_CHIP)
    return _esc(piece_heading(lesson, piece))


def _theme(lesson: Lesson) -> str:
    if not lesson.meta.get("theme_line_active", True):
        return ""
    return _inline(str(lesson.meta.get("theme") or ""))


def _notice(lesson: Lesson, piece: Piece) -> str:
    """The publisher's notice for this sheet's audience.

    A dict is the current shape; a bare string is what older lesson.yml
    files carry. Both are read rather than one being converted, so an
    approved Sunday does not have to be touched in order to print.
    """
    c = lesson.meta.get("copyright")
    if isinstance(c, str):
        return _inline(c)
    if isinstance(c, dict):
        key = ("teacher_guide_notice" if piece.type in TEACHER_FACING
               else "student_facing_notice")
        value = c.get(key)
        return _inline(str(value)) if value else ""
    return ""


def _memory_verse(lesson: Lesson, piece: Piece) -> str:
    verses = lesson.meta.get("memory_verses")
    if not isinstance(verses, dict):
        return ""
    value = verses.get(piece.level)
    return _inline(str(value)) if value else ""


def _hymn(lesson: Lesson) -> str:
    h = lesson.meta.get("hymn")
    if not isinstance(h, dict):
        return _esc(str(h)) if h else ""
    parts = [str(h["title"])] if h.get("title") else []
    if h.get("lsb"):
        parts.append(f"LSB {h['lsb']}")
    return _esc(" · ".join(parts))


def _plate_file(lesson: Lesson, key: str = "art") -> Path | None:
    """The week's painting on disk, when `art.source` names one.

    `art.source` may be a filename beside the week's content or a prose
    credit ("Schnorr von Carolsfeld, plate 42"). Only the first is a
    plate to print; the second is read as a credit and nothing more.
    """
    a = lesson.meta.get(key)
    if not isinstance(a, dict) or not a.get("source"):
        return None
    candidate = lesson.dir / str(a["source"])
    return candidate if candidate.is_file() else None


def _map(lesson: Lesson, section: Section | None, *, small: bool = False) -> str:
    """A piece's "The Map" section, with the week's map under its words.

    `map.source` in lesson.yml names an SVG beside the content, so the map
    and its labels are part of what is approved. `map.small` is the same
    map with fewer, larger labels, for a narrow place. It is set inline,
    because an SVG in an <img> cannot use the sheet's faces.
    """
    if section is None:
        return ""
    meta = dict(lesson.meta.get("map") or {})
    if small and meta.get("small"):
        meta["source"] = meta["small"]
    path = lesson.dir / str(meta["source"]) if meta.get("source") else None
    svg = path.read_text(encoding="utf-8") if path and path.is_file() else ""
    svg = svg[svg.index("<svg"):] if "<svg" in svg else ""
    return (f'<div class="map">{_title_line(_esc(section.heading))}'
            f"{_paragraphs(section.body)}{svg}</div>")


def _art(lesson: Lesson) -> tuple[str | None, str]:
    """The week's plate, and the line credited beneath it.

    When the file is not there the panel still prints, empty: the design
    system forbids a drawn substitute, and dropping the panel would
    reflow the rail and move the footer.
    """
    a = lesson.meta.get("art")
    if not isinstance(a, dict):
        return None, ""
    plate = _plate_file(lesson)
    # A filename is where the picture is, not who made it.
    source = a.get("credit") or (None if plate or str(a.get("source") or "").startswith("art/")
                                 else a.get("source"))
    credit = _esc(" · ".join(str(x) for x in (a.get("plate_title"), source) if x))
    if plate is not None:
        return f"{ASSET_DIR}/art/{plate.name}", credit
    return None, credit


def _rail_artwork(lesson: Lesson) -> str:
    src, credit = _art(lesson)
    return _artwork(src, credit)


# "The Law:" or "The Law." opening a paragraph. The convention holds on
# every teacher's guide and on the nursery notes, and it is the only thing
# that tells the two halves apart without reading them.
_LAW_LEAD = re.compile(r"^\s*(?:\*\*)?The\s+Law\s*[:.](?:\*\*)?\s*", re.I)
_GOSPEL_LEAD = re.compile(r"^\s*(?:\*\*)?The\s+Gospel\s*[:.](?:\*\*)?\s*", re.I)


def _pair_from(lesson: Lesson, section: Section | None) -> str:
    """The Law and the Gospel, side by side under their two rules.

    The piece's own section is preferred over `lesson.yml`'s two fields:
    it is what the pastor approved for this level, and the fields carry
    the shared summary. The split is structural, on the lead phrase the
    text already uses, so nothing here decides where one half ends.

    Whatever else the section holds — "Supplied verbatim", a teacher's
    note — is set above the pair rather than dropped. An earlier draft of
    this function kept only the two halves, and the line telling a
    teacher not to improvise the section disappeared with it.
    """
    if section is not None:
        law = gospel = ""
        lead: list[str] = []
        for kind, text in blocks(section.body):
            if kind == "rule":
                continue
            if not law and _LAW_LEAD.match(text):
                law = _broken(_LAW_LEAD.sub("", text))
            elif not gospel and _GOSPEL_LEAD.match(text):
                gospel = _broken(_GOSPEL_LEAD.sub("", text))
            else:
                lead.append(f"<p>{_broken(text)}</p>")
        if law or gospel:
            return (f"<div>{_title_line(_esc(section.heading))}"
                    f'{"".join(lead)}{_pair(law, gospel)}</div>')
        return _block(section)

    lg = lesson.meta.get("law_and_gospel")
    if isinstance(lg, dict) and (lg.get("law") or lg.get("gospel")):
        return (f'<div>{_title_line("Law and Gospel in This Text")}'
                f'{_pair(_inline(str(lg.get("law") or "")), _inline(str(lg.get("gospel") or "")))}'
                "</div>")
    return ""


_DEMAND = re.compile(r"^\*\*((?:What it )?demands?)\.\*\*\s+(.+)$", re.I | re.S)
_GIFT = re.compile(r"^\*\*(gift|what it gives)\.\*\*\s+(.+)$", re.I | re.S)


def _demand_and_gift(section: Section) -> str:
    """The rung that asks both, under the same two rules as Law and Gospel."""
    found = [t for k, t in blocks(section.body) if k != "rule"]
    if len(found) < 2:
        return ""
    demand, gift = _DEMAND.match(found[-2]), _GIFT.match(found[-1])
    if not (demand and gift):
        return ""
    return (f"<div>{_title_line(_esc(section.heading))}{''.join(_set(t) for t in found[:-2])}"
            '<div class="pair">'
            f'<div class="law">{_section_label(_inline(demand.group(1)), tone="law", small=True)}'
            f"<p>{_broken(demand.group(2))}</p></div>"
            f'<div class="gospel">{_section_label(_inline(gift.group(1)), small=True)}'
            f"<p>{_broken(gift.group(2))}</p></div></div></div>")


def _is_gospel(lesson: Lesson, verse: str) -> bool:
    """Is this verse out of the week's Gospel? Only then is the Gospel's
    reference the right one to print under it. A verse from Philippians
    was credited to John."""
    bare = re.sub(r"\s*\([^)]*\)\s*$", "", verse)
    found = words(bare)
    gospel = words(str(lesson.meta.get("gospel_text") or ""))
    return bool(found) and any(gospel[i:i + len(found)] == found
                               for i in range(len(gospel) - len(found) + 1))


def _navy_from(lesson: Lesson, section: Section | None, label: str,
               fallback_ref: str, *, inside: bool = False, beside: bool = False) -> str:
    """A section set as the one solid panel on the sheet.

    The first paragraph is the thing the room should leave with. A
    paragraph after it that is only a Scripture reference becomes the
    credit under it, read by the shared reference parser rather than by a
    guess about what a reference looks like. Everything further down the
    section is prose and prints under the panel, because it is approved
    text and this renderer does not choose what a family reads.
    """
    if section is None:
        return ""
    body = [(k, t) for k, t in blocks(section.body) if k != "rule"]
    if not body:
        return ""

    verse = _broken(body[0][1])
    rest = body[1:]
    whole = _VERSE.match(body[0][1])
    ref = fallback_ref if _is_gospel(lesson, body[0][1]) else ""
    if whole and _reference(whole.group("ref")):
        verse, ref = _broken(whole.group("verse")), _esc(whole.group("ref"))

    def is_ref(text: str) -> bool:
        bare = re.sub(r"\s*\([^)]*\)\s*$", "", text.strip())   # "Luke 7:13 (ESV)"
        return len(text.strip()) <= 60 and bool(parse_exact_reference(bare))

    if rest and is_ref(rest[0][1]):
        ref = _esc(rest[0][1].strip())
        rest = rest[1:]
    more = ""
    while len(rest) > 1 and is_ref(rest[1][1]):      # a second verse to learn
        more += (f'<p class="verse">{_broken(rest[0][1])}</p>'
                 f'<p class="ref">{_esc(rest[1][1].strip())}</p>')
        rest = rest[2:]

    if inside:
        more += "".join(f'<p class="told">{_broken(t)}</p>' for _, t in rest)
        rest = []
    tail = "".join(_set(t) for _, t in rest)
    panel = _navy(label, verse, ref)
    if more:
        panel = panel[:-len("</div>")] + more + "</div>"
    if beside and tail:
        return f'<div class="bands two">{panel}<div>{tail}</div></div>'
    return panel + (f'<div class="after-panel">{tail}</div>' if tail else "")


def _band(left: str, right: str) -> str:
    """Two blocks side by side with a hairline between, or the one there is."""
    if left and right:
        return f'<div class="bands two ruled"><div>{left}</div><div>{right}</div></div>'
    return left or right


def _frame(rail: str, substance: str, *, second: bool = False) -> str:
    """The rail and the week's substance, or one column when there is no rail."""
    if not rail:
        return f'<div class="frame one"><div class="stack">{substance}</div></div>'
    return (f'<div class="frame{" second" if second else ""}"><aside class="rail">{rail}</aside>'
            f'<div class="stack">{substance}</div></div>')


# ---------------------------------------------------------------------
# The three skeletons
#
# ui_kits/handouts/README.md: "Any new piece is one of these." Levels
# differ by name, never by layout.
# ---------------------------------------------------------------------

# The catechism section. Core Standards §4 locks the heading to "From the
# Small Catechism" on every guide at every level, and rules.yml enforces
# it; the guides currently carry "Catechism Connection" and "Catechism /
# Confessions", which lint already reports. All three are matched here so
# the section reaches its slot either way. Renaming it is the author's
# fix, not this renderer's.
CATECHISM = ("From the Small Catechism", "Catechism Connection",
             "Catechism / Confessions")

# design_standards/CLAUDE.md: "What Children Ask (or Discussion Guardrails
# for middle and high school)". The middle school guide carries both, so
# both are taken and stacked rather than one being chosen over the other.
QUESTIONS = ("Discussion Guardrails", "What Children Ask")


# 06-Piece-Specifications §6.1, "Layout. Pre-K/K, Primary, and
# Intermediate run single-column. Middle School and High School run
# two-column."
TWO_COLUMN_LEVELS = ("middle_school", "high_school")


def _guide_in_order(lesson: Lesson, piece: Piece, pool: Pool, *,
                    draft: bool) -> list[str]:
    """A guide in the order 06-Piece-Specifications §6.1 fixes.

    From October 18, 2026 a guide opens with At a Glance and The Lesson,
    and its text points forward: "printed below". The older three-page
    plan moved At a Glance behind the Gospel and The Lesson to the end,
    so those pointers were wrong. A guide written in the new order prints
    in the order it was written and approved.
    """
    chip = _chip_text(lesson, piece)
    credits = pool.take("Credits")
    columns = piece.level in TWO_COLUMN_LEVELS
    glance, the_lesson = pool.take("At a Glance"), pool.take("The Lesson")

    body: list[str] = []
    rest = pool.rest()
    while rest:
        section = rest.pop(0)
        name = _normalize_heading(section.heading)
        after = _normalize_heading(rest[0].heading) if rest else ""
        if name == "the text":
            body.append(_gospel_block(lesson, section))
        elif name.startswith("law and gospel"):
            body.append(_pair_from(lesson, section))
        elif _demand_and_gift(section):
            body.append(_demand_and_gift(section))
        elif _beside(piece.level, name, after):
            fine = name.startswith("from the small catechism")
            body.append(_band(_block(section, fine=fine), _block(rest.pop(0))))
        else:
            body.append(_block(section, cols=columns))
    page = "".join([
        _head(lesson, piece), _intro(lesson, piece),
        _frame(_block(glance, rail=True), _steps(the_lesson)),
        f'<div class="stack stack-lg">{"".join(body)}</div>',
    ])
    return _paginate([(page, False)], chip=_foot_name(lesson, piece),
                     date=_meta(lesson)[0], draft=draft,
                     credit=_credits(lesson, piece, credits))


def _guide_shared_outline(lesson: Lesson, piece: Piece, pool: Pool, *,
                          draft: bool) -> list[str]:
    """A guide in the shared outline, 06-Piece-Specifications §6.2.

    From January 3, 2027 the guide and the handout run in one order, so
    the guide prints in the order it was written and approved, with
    nothing lifted into a rail.
    """
    credits = pool.take("Credits")
    body = []
    for section in pool.rest():
        name = _normalize_heading(section.heading)
        if name == "the text":
            body.append(_gospel_block(lesson, section))
        elif name.startswith("law and gospel"):
            body.append(_pair_from(lesson, section))
        else:
            body.append(_block(section))
    page = "".join([_head(lesson, piece), _intro(lesson, piece),
                    f'<div class="stack stack-lg">{"".join(body)}</div>'])
    return _paginate([(page, False)], chip=_foot_name(lesson, piece),
                     date=_meta(lesson)[0], draft=draft,
                     credit=_credits(lesson, piece, credits))


def _opens_with(piece: Piece, heading: str) -> bool:
    return bool(piece.sections) and (
        _normalize_heading(piece.sections[0].heading) == heading)


def _beside(level: str, name: str, after: str) -> bool:
    """Do these two neighbours share a band?

    The pairs are the ones the designed packets set side by side. Primary
    works "What does this mean?" as questions, so there it stands beside
    the children's own; elsewhere it finishes "What does the text say?".
    """
    pairs = {("from the small catechism", "memory work hymn")}
    if level == "primary":
        pairs.add(("what does this mean", "what children ask"))
    else:
        pairs.add(("what does the text say", "what does this mean"))
    if level == "pre_k":
        pairs.add(("what children ask", "memory work hymn"))
    clean = lambda t: " ".join(w for w in re.findall(r"[a-z]+", t.lower()) if w != "and")
    return (clean(name), clean(after)) in pairs


def _foot_name(lesson: Lesson, piece: Piece) -> str:
    return f"{piece.order:02d} · {_chip_text(lesson, piece)}"


def _teacher_guide(lesson: Lesson, piece: Piece, pool: Pool, *,
                   draft: bool) -> list[str]:
    """Three pages, laid out as design_standards/CLAUDE.md lays them out.

    "Structure per skeleton" is specific about which block sits on which
    page, and this follows it rather than the one-line summary in
    ui_kits/handouts/README.md, which is where an earlier version of this
    function came from. That version put Law and Gospel on page 2, pulled
    the Catechism forward to page 1, and set Memory Work in the rail;
    all three belong elsewhere.

    Two slots the spec names have no section in the content: "Time Today"
    and, on most levels, "This Week in the Room". They are left empty.
    The artwork panel is not here either: readme.md puts it "at the foot
    of the student rail", and this is not a student piece.
    """
    date = _meta(lesson)[0]
    chip = _chip_text(lesson, piece)
    running = _running_meta(lesson, piece)
    threes = piece.level == "nursery_2"

    if piece.sections and _normalize_heading(piece.sections[0].heading) == "at a glance":
        return _guide_in_order(lesson, piece, pool, draft=draft)
    if _opens_with(piece, "review before class"):
        return _guide_shared_outline(lesson, piece, pool, draft=draft)

    needs = pool.take("What You Need")
    in_the_room = pool.take("This Week in the Room", "Lesson Overview")
    teacher = pool.take("For the Teacher")
    law_gospel = pool.take("Law and Gospel in this Text")
    memory = pool.take("Memory Work This Week", "Memory Work & Hymn",
                       "Memory Work")
    hymn = pool.take_prefix("Hymn")
    text = pool.take("The Text")
    questions = [s for s in (pool.take(q) for q in QUESTIONS) if s]
    catechism = pool.take(*CATECHISM)
    the_lesson = pool.take("The Lesson")
    prayer = pool.take("Closing Prayer")
    credits = pool.take("Credits")
    rest = pool.rest()

    # Page 1 — sidebar: what a teacher reaches for. Main column: the prep.
    # The threes' memory work is a line to say over them, so it goes with
    # what the teacher reaches for.
    rail = "".join([_block(needs, rail=True), _block(in_the_room, rail=True),
                    _block(memory, rail=True) if threes else ""])
    page1 = "".join([
        _head(lesson, piece), _intro(lesson, piece),
        _frame(rail, "".join([_block(teacher), _pair_from(lesson, law_gospel),
                              "" if threes else _block(memory), _block(hymn)])),
    ])

    # Page 2 — the Gospel in full, then the questions beside the Catechism,
    # or beside the story where a level has no Catechism.
    asked = "".join(_block(s) for s in questions)
    if asked and catechism:
        band = (f'<div class="bands two ruled"><div>{asked}</div>'
                f'{_block(catechism, fine=True)}</div>')
    elif asked and threes and len(rest) == 1:
        band = _band(_block(rest.pop()), asked)
    else:
        band = asked + _block(catechism)
    body2 = _gospel_block(lesson, text) + band + _flow(rest)
    page2 = "".join([
        _running_header(chip, running),
        f'<div class="stack stack-lg">{body2}</div>',
    ]) if body2 else ""

    # Page 3 — The Lesson. The spec prints every prayer inline at the step
    # that uses it; the closing prayer is set here as its own block
    # instead, because moving approved text inside a step is a decision
    # about where a teacher reads it and the guides disagree already. The
    # primary guide's Closing Prayer reads "See Step 6 above", so on that
    # level it is a pointer; on high school it is the prayer itself.
    body3 = _steps(the_lesson) + _prayer(prayer)
    page3 = "".join([
        _running_header(chip, running),
        f'<div class="stack stack-lg">{body3}</div>',
    ]) if body3 else ""

    parts = [(page1, False)]
    if page2:
        parts.append((page2, False))
    if page3:
        parts.append((page3, True))
    return _paginate(parts, chip=_foot_name(lesson, piece), date=date, draft=draft,
                     credit=_credits(lesson, piece, credits))


# A block has to be this long before it can be mistaken for the passage.
# `is_excerpt` answers "are these the publisher's words, in order", and a
# short instruction can satisfy that by accident where a paragraph of the
# Gospel cannot.
_PASSAGE_MIN_WORDS = 20


def _gospel_block(lesson: Lesson, text: Section | None, *, label: str = "") -> str:
    """The Gospel in full, and whatever the section says around it.

    The piece's "The Text" section holds two different things: a line
    telling the teacher how to read it, and the passage. When
    `lesson.yml` carries the publisher's text, the passage is set with
    the design system's Scripture component, two columns with red verse
    numbers. The instruction is not the passage and still has to print;
    an earlier version of this kept the heading and threw the rest away.

    Which blocks are the passage is answered by `scripture.is_excerpt`,
    the same reading the rule engine uses to hold a quotation to the
    text, rather than by a guess made here.
    """
    passage = str(lesson.meta.get("gospel_text") or "")
    if not passage:
        return _block(text)

    reference = str(lesson.meta.get("gospel") or "")
    passage = _number_verses(passage, reference)
    name = label or (_esc(text.heading) if text else "The Holy Gospel")
    heading = " · ".join(x for x in (name, _esc(reference)) if x)
    if text is not None:
        # Written a verse to a block, no one block is long enough to know
        # as the passage, so the section is read as a whole. Only when it
        # is the whole passage, word for word, is the publisher's setting
        # used in its place; anything else prints as the piece has it.
        body = re.sub(r"\s*\(ESV\)\s*$", "", text.body)
        if words(body) == words(passage):
            tag = " (ESV)" if body != text.body else ""
            return (f"<div>{_title_line(heading)}"
                    f"{_scripture(passage.rstrip() + tag)}</div>")
    around = []
    if text is not None:
        # An instruction above a passage written a verse to a block: the
        # run of blocks that is the whole passage is set as the passage,
        # and what stands before and after it still prints.
        found = [b for k, b in blocks(text.body) if k != "rule"]
        for i in range(len(found)):
            for j in range(len(found), i, -1):
                run = re.sub(r"\s*\(ESV\)\s*$", "", "\n\n".join(found[i:j]))
                if words(run) == words(passage):
                    tag = " (ESV)" if found[j - 1].rstrip().endswith("(ESV)") else ""
                    listed = [("- " + b if k == "bullet" else b)
                              for k, b in blocks(text.body) if k != "rule"]
                    before = _paragraphs("\n\n".join(listed[:i])) if i else ""
                    after = _paragraphs("\n\n".join(listed[j:])) if listed[j:] else ""
                    before = before and f'<div style="margin-bottom:6px">{before}</div>'
                    return (f"<div>{_title_line(heading)}{before}"
                            f"{_scripture(passage.rstrip() + tag)}{after}</div>")
        for kind, block in blocks(text.body):
            if kind == "rule":
                continue
            if (len(words(block)) >= _PASSAGE_MIN_WORDS
                    and is_excerpt(block, passage)):
                continue          # the passage itself, set below
            around.append(_copy(block))
    return (f"<div>{_title_line(heading)}{''.join(around)}"
            f"{_scripture(passage)}</div>")


def _activity(section: Section) -> str:
    """One activity. "Draw …" is given somewhere to draw."""
    out = []
    for kind, text in blocks(section.body):
        if kind == "rule":
            continue
        out.append(_paragraphs("- " + text if kind == "bullet" else text))
        if kind == "body" and text.startswith("Draw ") and "line" not in text:
            out.append('<div class="draw"></div>')
    return f'<div>{_title_line(_esc(section.heading))}{"".join(out)}</div>'


def _student_handout(lesson: Lesson, piece: Piece, pool: Pool, *,
                     draft: bool) -> list[str]:
    """What the room reads together, then what the child does.

    First sheet: the hymn and the plate in the rail, the Catechism and the
    Gospel beside them. Second sheet: the memory panel and the Closing in
    the rail, the activities beside them. High School does not recite the
    Catechism, so its memory verse and first activity come forward and
    the Catechism stands in the second rail. Middle School's memory verse
    comes forward too. A piece without a printed
    stanza is short enough for one sheet and keeps it.
    """
    chip = _chip_text(lesson, piece)
    reference = _meta(lesson)[2]
    shared = _opens_with(piece, "opening prayer") and piece.has_section("Introduction")
    opening = pool.take("Introduction") if shared else None
    chart = pool.take("The Map") if shared else None
    older = piece.level in TWO_COLUMN_LEVELS

    catechism = pool.take("From the Small Catechism", "Catechism Connection")
    memory = pool.take("Memory Work")
    prayer = pool.take("Closing Prayer", "Pray this Together")
    credits = pool.take("Credits")
    collect = pool.take("Opening Prayer", "The Collect", "Collect")
    stanza = pool.take("Hymn")
    text = pool.take("The Text")
    closing = pool.take("Closing")
    activities = pool.rest()

    song = _block(stanza, rail=True)
    if not song and _hymn(lesson):
        song = _tint([("Hymn", f"<p>{_hymn(lesson)}</p>")])
    panel = _navy_from(lesson, memory, "Memory Work", reference, inside=True)
    if not panel:
        panel = _navy("Memory Work", _memory_verse(lesson, piece), reference)
    gospel = ""
    if text or lesson.meta.get("gospel_text"):
        gospel = _gospel_block(lesson, text)
    said = _prayer(collect) + _prayer(prayer)
    plate = _rail_artwork(lesson)
    work = [_activity(s) for s in activities]
    recited = _block(catechism, fine=True)
    end = _block(closing, rail=True)

    if shared:
        # 06-Piece-Specifications §7b. First sheet: what is said and sung
        # and the introduction, beside the text. Second sheet: the work
        # with what is said together at the end beside it, and the
        # Catechism across the foot. Two sheets is the limit, and this is
        # what fits on two.
        frames = [(_prayer(collect) + song + _block(opening, rail=True), gospel),
                  (panel + _prayer(prayer) + end + plate,
                   ("" if older else _map(lesson, chart)) + "".join(work))]
    elif stanza and text:
        if piece.level == "high_school":
            first = (song + panel + plate, gospel + "".join(work[:1]))
            second = (_block(catechism, rail=True) + said + end, "".join(work[1:]))
        elif piece.level == "middle_school":
            # Its activities are the longest, so the second page is theirs.
            first = (song + panel + plate, recited + gospel)
            second = (said + end, "".join(work))
        else:
            first = (song + plate, recited + gospel)
            second = (panel + said + end, "".join(work))
        frames = [first, second]
    else:
        frames = [(song + _block(catechism, rail=True) + said + end + plate,
                   gospel + panel + "".join(work))]

    parts = []
    for i, (rail, substance) in enumerate(frames):
        top = (_running_header(chip, _running_meta(lesson, piece)) if i
               else _head(lesson, piece) + _intro(lesson, piece))
        foot = ""
        if shared and i:
            # The older levels' work fills its column, so their map stands
            # small beside the Catechism.
            foot = _block(catechism, fine=True, cols=True)
            if older and chart:
                foot = f'<div class="with-map">{_map(lesson, chart, small=True)}{foot}</div>'
            foot = f'<div class="stack" style="margin-top:12px">{foot}</div>'
        parts.append((top + _frame(rail, substance, second=bool(i)) + foot, False))
    return _paginate(parts, chip=_foot_name(lesson, piece), date=_meta(lesson)[0],
                     draft=draft, credit=_credits(lesson, piece, credits))


def _craft_page(lesson: Lesson, piece: Piece, pool: Pool, *,
                draft: bool) -> list[str]:
    """The student frame without the Gospel or the hymn.

    06-Piece-Specifications §7, "no printed text to mark up, no hymn
    section", because its children do not read yet. Its coloring sheet
    follows on a page of its own.
    """
    memory = pool.take("Memory Work")
    collect = pool.take("Opening Prayer", "The Collect", "Collect")
    prayer = pool.take("Closing Prayer", "Pray this Together")
    credits = pool.take("Credits")
    closing = pool.take("Closing")
    chart = _map(lesson, pool.take("The Map"))
    panel = _navy_from(lesson, memory, "Memory Work", _meta(lesson)[2], inside=True)
    if not panel:
        panel = _navy("Memory Work", _memory_verse(lesson, piece), _meta(lesson)[2])
    rail = "".join([_prayer(collect), panel, _prayer(prayer),
                    _block(closing, rail=True), _rail_artwork(lesson)])
    page = (_head(lesson, piece) + _intro(lesson, piece)
            + _frame(rail, _flow(pool.rest()) + chart))
    pages = _paginate([(page, False)], chip=_foot_name(lesson, piece),
                      date=_meta(lesson)[0], draft=draft,
                      credit=_credits(lesson, piece, credits))
    art = lesson.meta.get("craft_art")
    coloring = _plate_file(lesson, "craft_art")
    if coloring is not None and art.get("piece", piece.id) == piece.id:
        pages.append(_plate_page(coloring.name, "Coloring sheet", draft=draft))
    return pages


def _family_take_home(lesson: Lesson, piece: Piece, pool: Pool, *,
                      draft: bool) -> list[str]:
    """Two sheets, no rail: flowing bands, as the design system has it."""
    chip = _chip_text(lesson, piece)
    verse = pool.take("The Verse to Say this Week", "Memory Work")
    heard = pool.take("What They Heard")
    question = pool.take("One Question at Dinner")
    parents = pool.take("A Word for the Parents")
    catechism = pool.take("From the Small Catechism")
    prayer = pool.take("Pray this Together", "Closing Prayer")
    hymn = pool.take_prefix("This Week's Hymn")
    study = pool.take("For Further Study")
    credits = pool.take("Credits")
    rest = pool.rest()

    panel = _navy_from(lesson, verse, _esc(verse.heading) if verse else "",
                       _meta(lesson)[2], beside=True)
    page1 = "".join([
        _head(lesson, piece),
        f'<div class="stack stack-lg">{_intro(lesson, piece)}'
        f"{_band(_block(heard), _block(parents))}{panel}</div>",
    ])

    asked = ""
    if question:
        found = [t for k, t in blocks(question.body) if k != "rule"]
        asked = (f"<div>{_section_label(_esc(question.heading))}"
                 + (f'<h3 class="ttl">{_broken(found[0])}</h3>' if found else "")
                 + "".join(_set(t) for t in found[1:]) + "</div>")
    body2 = (_band(asked + _prayer(prayer), _block(catechism, fine=True))
             + _band(_block(hymn, rail=True), _block(study, rail=True)) + _flow(rest))
    parts = [(page1, False)]
    if body2:
        parts.append((_running_header(chip, _running_meta(lesson, piece))
                      + f'<div class="stack stack-lg">{body2}</div>', False))
    return _paginate(parts, chip=_foot_name(lesson, piece), date=_meta(lesson)[0],
                     draft=draft, credit=_credits(lesson, piece, credits))


_HOUR = re.compile(r"^\*\*(?P<when>\d[^*]*?)\.?\*\*\s*(?P<text>.*)$", re.S)
_ASIDE = re.compile(r"^\*\*(?P<label>[^*]+?)\.?\*\*\s*(?P<text>.+)$", re.S)


def _hour(section: Section) -> str:
    """The Hour in the Nursery: the clock beside what happens then."""
    rows: list[dict] = []
    after: list[str] = []
    before: list[str] = []
    for kind, text in blocks(section.body):
        if kind == "rule":
            continue
        m = _HOUR.match(text) if kind == "body" else None
        aside = _ASIDE.match(text) if kind == "body" else None
        if m:
            rows.append({"when": m.group("when"),
                         "body": [_copy(m.group("text"))] if m.group("text") else [],
                         "items": []})
        elif kind == "bullet" and rows and not after:
            rows[-1]["items"].append(text)
        elif aside and rows:
            after.append(_tint([(_inline(aside.group("label")),
                                 f'<p>{_broken(aside.group("text"))}</p>')]))
        else:
            (after if rows else before).append(
                _paragraphs("- " + text if kind == "bullet" else text))
    steps = "".join(
        _step(r["when"], "", r["body"] + (
            [_paragraphs("\n".join("- " + t for t in r["items"]))] if r["items"] else []))
        for r in rows)
    return (f'<div class="stack stack-sm">{_title_line(_esc(section.heading))}'
            f'{"".join(before)}{steps}{"".join(after)}</div>')


def _nursery_notes(lesson: Lesson, piece: Piece, pool: Pool, *,
                   draft: bool) -> list[str]:
    """The one thing in the rail, the story beside it, and then the hour."""
    chip = _chip_text(lesson, piece)
    thing = pool.take("The One Thing")
    breath = pool.take("This Week's Gospel, in One Breath")
    big_kids = pool.take("What the Big Kids Are Learning")
    hour = pool.take("The Hour in the Nursery")
    prayer = pool.take("Closing Prayer")
    credits = pool.take("Credits")

    panel = _navy_from(lesson, thing, _esc(thing.heading) if thing else "", "",
                       inside=True)
    rail = panel + _block(breath, rail=True) + _block(big_kids, rail=True)
    close = _prayer(prayer)
    page = (_head(lesson, piece) + _intro(lesson, piece)
            + _frame(rail, _flow(pool.rest()) + ("" if hour else close)))
    parts = [(page, False)]
    if hour:
        parts.append((_running_header(chip, _running_meta(lesson, piece))
                      + f'<div class="stack stack-lg">{_hour(hour)}{close}</div>', False))
    return _paginate(parts, chip=_foot_name(lesson, piece), date=_meta(lesson)[0],
                     draft=draft, credit=_credits(lesson, piece, credits))


def _teaching_picture(lesson: Lesson, piece: Piece, pool: Pool, *,
                      draft: bool) -> list[str]:
    """06-Piece-Specifications §9b: one sheet, both sides.

    "Front. The week's picture, as large as the page allows. Nothing else
    is printed on the front: no title, no caption, no credit." The back
    is for the teacher, and carries no hymn, prayer or Gospel text.
    """
    credits = pool.take("Credits")
    back = "".join([
        _head(lesson, piece), _intro(lesson, piece),
        '<div class="stack stack-lg">'
        + "".join(_block(s, cols=any(t.startswith("**") for _, t in blocks(s.body)))
                  for s in pool.rest()) + "</div>",
    ])
    pages = _paginate([(back, False)], chip=_foot_name(lesson, piece),
                      date=_meta(lesson)[0], draft=draft,
                      credit=_credits(lesson, piece, credits))
    plate = _plate_file(lesson)
    if plate is None:
        return pages
    _, credit = _art(lesson)
    return [_plate_page(plate.name, credit, draft=draft)] + pages


SKELETONS = {
    "teacher_guide": _teacher_guide,
    "student_handout": _student_handout,
    "craft_page": _craft_page,           # the student frame, without a text
    "family_take_home": _family_take_home,
    "nursery_notes": _nursery_notes,
    "teaching_picture": _teaching_picture,
}


# ---------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------

DOC = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="source-sha256" content="{source_hash}">
<link rel="stylesheet" href="{assets}/tokens/{stylesheet}">
</head>
<body>
{continuation}
{pages}
</body>
</html>
"""


def filename(piece: Piece, *, draft: bool = False) -> str:
    return f"{piece.order:02d}-{piece.id}" + ("-DRAFT" if draft else "") + ".html"


def render(lesson: Lesson, piece: Piece, source_hash: str, out_path: Path,
           *, draft: bool = False) -> Path:
    """One piece, as the printed sheets the design system describes."""
    pool = Pool(piece)
    # An unknown piece type still prints. The student skeleton is the
    # plainest of the three, and a sheet set in the wrong frame is a
    # thing a reviewer can see; a piece that silently fails to build is
    # how five of twelve went missing.
    skeleton = SKELETONS.get(piece.type, _student_handout)
    pages = skeleton(lesson, piece, pool, draft=draft)

    title = f"{piece_heading(lesson, piece)} · {lesson.meta.get('liturgical_day') or ''}"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        DOC.format(title=_esc(title.strip(" ·")), source_hash=_esc(source_hash),
                   assets=ASSET_DIR, stylesheet=STYLESHEET_NAME,
                   continuation='<template id="continuation-header">' +
                   _running_header(_chip_text(lesson, piece),
                                   _running_meta(lesson, piece)) +
                   '</template>',
                   pages="\n".join(pages)),
        encoding="utf-8", newline="\n")
    return out_path
