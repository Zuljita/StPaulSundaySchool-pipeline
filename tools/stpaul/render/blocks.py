"""One block parser, shared by every renderer.

A section body is Markdown. Deciding what each paragraph *is* — a
bullet, a quoted Scripture block, a subhead, a horizontal rule to be
dropped — is a reading of the source, and every renderer has to reach
the same reading or the outputs stop being the same document.

That is not hypothetical. The handouts and the app were two independent
derivations of one text, nobody wrote them to disagree, and nothing made
them agree; 5 of 12 pieces never reached the app and of the 7 that did,
0 matched the print. A second copy of this function is the same shape of
mistake in miniature: DOCX would set a line as a bullet and the site
would set it as a paragraph, and no test would notice.

So it lives here, once, and `sheet` and `site` both import it.
"""

from __future__ import annotations

import re
from typing import Iterator

# No horizontal rules anywhere, including the ones Markdown makes from
# "---". The rule came from the brand standard Core Standards section 5
# retired; the design system that replaced it draws structure with ruled
# edges on real elements and has no free-standing rule either, so every
# renderer still drops these.
RULE = re.compile(r"-{3,}|\*{3,}|_{3,}")

# A long run of underscores on its own is a line for a student to write
# on, not a rule. Read as a rule, every such line vanished from print.
WRITING_LINE = re.compile(r"_{10,}(\s*\n\s*_{10,})*")

BULLET = re.compile(r"^[-*☐]\s+")


_TABLE_RULE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")


def _is_table(block: str) -> bool:
    rows = block.splitlines()
    return (len(rows) >= 2 and all(r.lstrip().startswith("|") for r in rows)
            and _TABLE_RULE.match(rows[1].strip()) is not None)


def table_rows(block: str) -> tuple[list[str], list[list[str]]]:
    """A table block as (header cells, body rows). An empty header is []."""
    def cells(line: str) -> list[str]:
        return [c.strip() for c in line.strip().strip("|").split("|")]
    rows = block.splitlines()
    head = cells(rows[0])
    return (head if any(head) else []), [cells(r) for r in rows[2:]]


def lines(text: str) -> list[str]:
    """The lines a reader should see in one block.

    A stanza, a numbered list and a run of questions are written one to a
    line, and the line is part of the approved text. Prose wrapped by an
    editor is not: it carries on in lower case, mid-sentence. Only that
    second shape is joined back into one line.
    """
    found = [l.strip() for l in (text or "").splitlines() if l.strip()]
    wrapped = any(l[0].islower() for l in found[1:])
    return [" ".join(found)] if wrapped else found


def blocks(body: str) -> Iterator[tuple[str, str]]:
    """Split a section body into (kind, text) pairs.

    Kinds:
      rule       a horizontal rule. Every renderer drops it.
      write      ruled lines to write on, one per line of underscores.
      scripture  a "> " quoted block. Set apart, and always black in print.
      bullet     one item of a "- ", "* " or checkbox list.
      subhead    a "### " heading inside a section.
      table      a Markdown table. `table_rows` reads it.
      body       an ordinary paragraph.
    """
    for raw in re.split(r"\n\s*\n", body):
        block = raw.strip()
        if not block:
            continue
        if WRITING_LINE.fullmatch(block):
            yield ("write", block)
        elif RULE.fullmatch(block):
            yield ("rule", block)
        elif block.startswith("> "):
            yield ("scripture", "\n".join(l[2:] for l in block.splitlines()))
        elif block.startswith(("- ", "* ", "☐ ")):
            for line in block.splitlines():
                yield ("bullet", BULLET.sub("", line))
        elif block.startswith("### "):
            yield ("subhead", block[4:])
        elif _is_table(block):
            yield ("table", block)
        else:
            yield ("body", block)
