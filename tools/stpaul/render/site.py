"""The public web site.

A fourth renderer, beside handoff, DOCX and PDF, run in the same pass
over the same parse of the same approved bytes. That is the whole point
of it existing here rather than somewhere else.

WHY THIS REPLACES AN EXPORT

The Base44 export is a file handed to another system that then re-derives
a reading of it. `fetch_app.py`, `drift.py` and `import_app.py` are all
instruments for measuring how far that second reading drifted from the
first, and the answer, once, was that 5 of 12 pieces never arrived and 0
of the 7 that did matched the print. `source_sha256` exists because
nothing else could answer "are these the same document?"

When the site is rendered here, the question stops being askable. There
is no second derivation to drift. A page carries the same hash as the
handout in the same colophon, because both came out of this one call.

DETERMINISM

No clock, no network, no model, no randomness. Two builds of the same
approved bytes produce byte-identical HTML. `build.py` records the build
time in BUILD-PROVENANCE.json, deliberately outside the rendered files,
and nothing here may put a timestamp in a page.

ESCAPING

Every string that comes out of `content/` is HTML-escaped, including the
ones that look like markup. Imported content has carried raw tags before
(`import_app.detag` exists for exactly that), and this site is public.
A literal `<sup>` showing through on a page is a loud bug somebody fixes;
unescaped curriculum text on a public origin is an injection vector. The
loud failure is the correct trade.
"""

from __future__ import annotations

import html
import hashlib
import json
from datetime import date, timedelta
import re
import shutil
from pathlib import Path

from ..model import Lesson, Piece
from . import package
from .appexport import LEVEL_HEADINGS, LEVEL_ORDER
from .blocks import blocks, lines, table_rows
from .handoff import LEVEL_LABELS, PIECE_LABELS, intro, piece_heading
from .sheet import ASSET_DIR, _plate_file

# Inline emphasis, matched the same way sheet.py matches it.
INLINE = re.compile(r"(\*\*.+?\*\*|\*.+?\*)")

# Where the printable handouts live once published. The site links to
# them; it does not carry them.
HANDOUT_ROOT = "/handouts"

# The captions under a piece's picture. The site's words, not the
# lesson's, and named here so fidelity.py can know them as such.
# The link to the printable at the foot of a piece.
PDF_LABEL = "Download the PDF"

PICTURE_CAPTION = "Tap the picture to see it full size."
COLORING_CAPTION = "The coloring sheet. The PDF prints it full page."

# The pastor's recording for teachers, served beside the lesson page. The
# heading is what the teacher's guides call it.
PODCAST_FILE = "podcast.m4a"
PODCAST_ID = "podcast"
PODCAST_TITLE = "Pastor Wolfmueller's Podcast"
PODCAST_NOTE = "For teachers, before you teach this lesson."

# St. Paul Brand Standards. Navy is the launcher and browser
# chrome colour; paper is what a page is painted on before the CSS lands.
THEME_COLOR = "00255b"
BACKGROUND_COLOR = "fcf8f1"

# The piece list's own id, and the key the catch-all group files under.
# Both are anchors a teacher may bookmark, so they are constants rather
# than strings written twice.
PIECES_ID = "pieces"
OTHER_LEVEL = "other"

APP_NAME = "St. Paul Sunday School"
APP_SHORT_NAME = "Sunday School"


# ---------------------------------------------------------------------
# The stylesheet
#
# The St. Paul Brand Standards, as Pastor Wolfmueller chose for the app on
# 2026-12-22: Parchment by day and Nocturne in dark mode, Playfair Display
# over Inter, the charcoal panel with its apricot title, soft tiles. The
# printed handouts keep design_standards/; only the site changed. The
# arrangement is still that of the Base44 app this site replaces. One
# stylesheet, served once and cached, rather than a copy in every page.
# ---------------------------------------------------------------------

STYLESHEET = """\
@import url("https://fonts.googleapis.com/css2?family=Inter:ital,wght@0,400;0,500;0,600;0,700;1,400\
&family=Playfair+Display:ital,wght@0,500;0,700;0,800;1,500&display=swap");

:root {
  /* Both themes are real, so say so: this paints the canvas before the
     CSS lands and styles the scrollbars. */
  color-scheme: light dark;

  /* Parchment. */
  --surface: #fcf8f1;
  --raised: #f4ede2;
  --control: #eae4d9;
  --on-control: #1c242f;
  --panel: #252525;
  --on-panel: #f3ece0;
  --apricot: #efab66;
  --ink: #1c242f;
  --ink-muted: #51565b;
  --hairline: #eae4d9;
  --brand: #00255b;
  --on-brand: #fcf8f1;
  --crimson: #a51717;
  --glow: transparent;
  --draft-bg: #a51717;
  --draft-ink: #ffffff;

  /* A line drawing is black ink on no background, in both themes. */
  --picture-ground: #ffffff;

  --font-display: "Playfair Display", "Didot", Georgia, serif;
  --font-body: Inter, system-ui, -apple-system, "Segoe UI", sans-serif;
  --measure: 38rem;
}

@media (prefers-color-scheme: dark) {
  /* Nocturne. */
  :root:not([data-theme="light"]) {
    --surface: #03060e;
    --raised: #151e2b;
    --control: #314259;
    --on-control: #ffffff;
    --panel: #252018;
    --ink: #f3ece0;
    --ink-muted: #cdc2ae;
    --hairline: #314259;
    --brand: #e2ce6d;
    --on-brand: #03060e;
    --crimson: #ff9a8f;
    --glow: rgba(239, 171, 102, 0.18);
  }
}

*, *::before, *::after { box-sizing: border-box; }

/* The bar stays put, so a jump down the page lands below it. */
html { scroll-padding-top: 5rem; }

body {
  margin: 0;
  background: var(--surface);
  color: var(--ink);
  font-family: var(--font-body);
  font-size: 1rem;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
  -webkit-text-size-adjust: 100%;
}

a { color: var(--brand); text-decoration-thickness: 1px; text-underline-offset: 3px; }
a:hover { color: var(--ink); }
a:focus-visible, summary:focus-visible, button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.wrap, .masthead { max-width: 46rem; margin: 0 auto; padding-inline: 1rem; }
.wrap { padding-bottom: 4rem; }

/* --- the bar ------------------------------------------------------ */

/* The way home at the upper left of every page but home itself, then the
   logo. It stays there as the page scrolls. */
.bar { position: sticky; top: 0; z-index: 1; background: var(--surface); }
.bar > div {
  display: flex;
  align-items: center;
  gap: clamp(0.5rem, 2.4vw, 0.875rem);
  max-width: 46rem;
  min-height: 4rem;
  margin: 0 auto;
  padding: 0.5rem 1rem;
}
.homebar a {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 2.75rem;
  height: 2.75rem;
  color: var(--ink);
  background: var(--raised);
  border-radius: 10px;
}
.homebar a:hover { background: var(--control); }
.homebar svg { fill: none; stroke: currentColor; stroke-width: 1.5;
  stroke-linecap: round; stroke-linejoin: round; }
/* The logo and the name share one line down to the narrowest phone. The
   standard's smallest horizontal logo is 120px wide. */
.bar .logo img { display: block; width: clamp(120px, 38vw, 226px); height: auto; }
.bar .name {
  margin: 0;
  padding-left: clamp(0.5rem, 2.4vw, 0.875rem);
  border-left: 1px solid var(--ink-muted);
  font-family: var(--font-display);
  font-size: clamp(0.875rem, 4.5vw, 1.5rem);
  font-weight: 700;
  line-height: 1.3;
  white-space: nowrap;
}

/* --- headers ------------------------------------------------------ */

h1, h2, .display { font-family: var(--font-display); }

.masthead h1 {
  font-weight: 800;
  font-size: clamp(2.75rem, 9vw, 4rem);
  line-height: 1;
  letter-spacing: -0.02em;
  margin: 0.75rem 0.25rem 1.25rem;
}
.masthead .sub { margin: -0.75rem 0.25rem 1.5rem; font-size: 1.125rem; color: var(--ink-muted); }

/* The charcoal panel: inset from the edge, never full bleed. */
.panel {
  display: block;
  background: var(--panel);
  color: var(--on-panel);
  border-radius: 24px;
  padding: 1.5rem 1.5rem 1.625rem;
  margin: 0.25rem 0 1rem;
  text-decoration: none;
  box-shadow: 0 0 80px var(--glow);
}
.panel .eyebrow { display: block; font-weight: 700; font-size: 0.9375rem; line-height: 1.3;
  text-transform: uppercase; margin: 0; }
.panel .title, .masthead .panel h1 {
  display: block;
  font-family: var(--font-display);
  font-weight: 800;
  font-size: clamp(2.125rem, 8vw, 3.25rem);
  line-height: 1.02;
  letter-spacing: -0.02em;
  color: var(--apricot);
  margin: 0.6rem 0 0;
}
.panel .about { display: block; margin: 0.8rem 0 0; }
.panel .piece { display: block; margin: 0.8rem 0 0; font-family: var(--font-display);
  font-style: italic; font-weight: 500; font-size: 1.375rem; line-height: 1.25; }
.panel .piece + .about { margin-top: 0.35rem; }

/* On the home screen the panel is the big button for the current lesson. */
a.panel { padding: 1.75rem 1.5rem 1.875rem; }
a.panel .title { font-size: clamp(2.75rem, 11vw, 4rem); line-height: 1; }
a.panel .about { font-size: 1.125rem; line-height: 1.5; margin-top: 1.125rem; }
a.panel .piece { margin-top: 0.35rem; }
a.panel .btn { margin-top: 1.5rem; }
a.panel:hover { color: var(--on-panel); }

.btn, .package a, .install {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 2.75rem;
  padding: 0.75rem 1.5rem;
  font-family: var(--font-body);
  font-size: 1rem;
  font-weight: 600;
  letter-spacing: 0.01em;
  line-height: 1.2;
  text-align: center;
  text-transform: uppercase;
  text-decoration: none;
  color: var(--on-control);
  background: var(--control);
  border: 0;
  border-radius: 10px;
}
.package a { display: flex; color: var(--on-brand); background: var(--brand); }
.package a:hover { color: var(--on-brand); text-decoration: underline; }
.package { margin: 0 0 0.75rem; max-width: none; }
.package .note { display: block; font-size: 0.8125rem; color: var(--ink-muted);
  margin-top: 0.4rem; text-align: center; }

/* --- navigation tiles --------------------------------------------- */

.program { display: grid; grid-template-columns: 1fr 1fr; gap: 0.5rem; }
.program a {
  position: relative;
  font-family: var(--font-display);
  font-size: 1.25rem;
  font-weight: 500;
  line-height: 1.2;
  text-align: center;
  text-decoration: none;
  color: var(--ink);
  background: var(--raised);
  border-radius: 10px;
  padding: 1rem 0.5rem 1.25rem;
}
.program a.wide, .program a:last-child { grid-column: 1 / -1; }
.program a:hover { background: var(--control); }
.program a::after {
  content: "";
  position: absolute;
  left: 50%;
  bottom: 9px;
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.7;
}

/* --- cards -------------------------------------------------------- */

.card {
  display: block;
  background: var(--raised);
  color: var(--ink);
  border-radius: 24px;
  padding: 1.25rem 1.5rem;
  margin: 0 0 0.75rem;
  text-decoration: none;
}
a.card:hover { background: var(--control); }
.card .top { display: flex; justify-content: space-between; align-items: baseline; gap: 0.75rem; }
.card .date, .card .open { font-size: 0.8125rem; line-height: 1.4; color: var(--ink-muted); }
.card .open { font-weight: 600; color: var(--brand); }
.card .day {
  display: block;
  font-family: var(--font-display);
  font-weight: 700;
  font-size: 1.625rem;
  line-height: 1.2;
  color: var(--brand);
  margin: 0.1rem 0 0.25rem;
}
.card .about { display: block; }

/* --- sections ----------------------------------------------------- */

section { margin: 0 0 2.25rem; }
h2.section, h2.group {
  font-weight: 700;
  font-size: clamp(1.75rem, 6vw, 2.25rem);
  line-height: 1.1;
  letter-spacing: -0.01em;
  margin: 0 0 0.75rem;
}
h2.group { margin: 2.5rem 0 1rem; }
.backlink + h2.group, .backlink + section > h2.group:first-child { margin-top: 0; }
h3.subhead { font-size: 1.0625rem; font-weight: 700; margin: 1.5rem 0 0.35rem; }

p { margin: 0 0 0.9rem; max-width: var(--measure); }
ul { margin: 0 0 1rem; padding-left: 1.2rem; max-width: var(--measure); }
li { margin-bottom: 0.35rem; }

blockquote.scripture {
  margin: 1.25rem 0;
  padding: 0.15rem 0 0.15rem 1.1rem;
  border-left: 3px solid var(--brand);
  max-width: var(--measure);
}
blockquote.scripture p:last-child { margin-bottom: 0; }

.picture { margin: 0 0 2.25rem; }
.picture img { display: block; max-width: 100%; height: auto; border-radius: 10px;
  background: var(--picture-ground); }
/* On the lesson page the picture does not push the reading off the screen. */
.picture.small img { max-height: 24rem; width: auto; }
.picture figcaption { font-size: 0.8125rem; color: var(--ink-muted); margin-top: 0.5rem; }

/* --- the lesson page ---------------------------------------------- */

.lawgospel > div { padding-left: 1.1rem; margin-bottom: 1rem; max-width: var(--measure); }
.lawgospel .law { border-left: 3px solid var(--crimson); }
.lawgospel .gospel { border-left: 3px solid var(--brand); }
.lawgospel .label { display: block; font-weight: 700; text-transform: uppercase;
  font-size: 0.9375rem; margin-bottom: 0.2rem; }
.lawgospel .law .label { color: var(--crimson); }
.lawgospel .gospel .label { color: var(--brand); }

.level > h3 { font-family: var(--font-display); font-weight: 700; font-size: 1.5rem;
  line-height: 1.2; margin: 0 0 0.4rem; }
.pieces { list-style: none; margin: 0; padding: 0; max-width: none; }
.pieces li {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.4rem 0.9rem;
  padding: 0.6rem 0;
  margin: 0;
}
.pieces li + li { border-top: 1px solid var(--control); }
.pieces .name { flex: 1 1 10rem; font-size: 1.125rem; }
.pieces .dl { font-size: 0.8125rem; font-weight: 600; }
.levels { margin-bottom: 1.5rem; }

/* The browser's own player, so it needs no script. */
.podcast audio { display: block; width: 100%; margin-top: 0.75rem; }

/* --- grade filter ------------------------------------------------- */
/* Anchors and :target, never script. The site is allowed exactly one
   JavaScript file and it registers the service worker; a link costs
   nothing. A browser without :has() shows every level. */

.levelfilter { display: flex; flex-wrap: wrap; gap: 0.5rem; margin: 0 0 1.5rem; }
.chip, .backlink {
  display: inline-block;
  font-size: 0.875rem;
  font-weight: 500;
  line-height: 1.4;
  text-decoration: none;
  white-space: nowrap;
  color: var(--ink);
  background: var(--raised);
  border-radius: 10px;
  padding: 0.6rem 0.85rem;
}
.backlink { margin-bottom: 1.5rem; }
.chip:hover, .backlink:hover { background: var(--control); }
.chip.here { font-weight: 600; color: var(--on-brand); background: var(--brand); }

/* Both of these are :has() rules, and the second one keeps the prefix on
   purpose. Dropping it reads like a tidy-up and is not: the hide scores
   (0,4,0) and a bare `.levels > .level:target` scores (0,3,0), so the
   hide wins and a filtered page renders with no pieces on it at all. */
.levels:has(> .level:target) > .level { display: none; }
.levels:has(> .level:target) > .level:target { display: block; }

/* With a class chosen, that chip is the lit one. */
body:has(.level:target) .chip.here { font-weight: 500; color: var(--ink); background: var(--raised); }

/* --- learn by heart ----------------------------------------------- */
/* A level opens and closes with no script: <details> does it alone. */

.memory { background: var(--raised); border-radius: 24px; margin: 0 0 0.75rem; padding: 0 1.5rem; }
.memory summary { cursor: pointer; list-style: none; position: relative; padding: 1.25rem 2rem 1.25rem 0; }
.memory summary::-webkit-details-marker { display: none; }
.memory summary::after {
  content: "";
  position: absolute;
  right: 0.25rem;
  top: 1.7rem;
  width: 0.6rem;
  height: 0.6rem;
  border: solid var(--ink-muted);
  border-width: 0 1.5px 1.5px 0;
  transform: rotate(45deg);
}
.memory[open] summary::after { transform: rotate(-135deg); }
.memory .name { font-family: var(--font-display); font-weight: 700; font-size: 1.625rem;
  line-height: 1.2; color: var(--brand); }
.memory .contents { display: block; margin-top: 0.2rem; }
.memory .meta { display: block; margin-top: 0.25rem; font-size: 0.8125rem; color: var(--ink-muted); }
.memory .text { padding: 0 0 1rem; }

/* --- install ------------------------------------------------------ */
/* Hidden until the browser says the site can be installed, which is the
   only moment the offer means anything. */
.install { margin: 2rem 0 0; cursor: pointer; }
.install[hidden] { display: none; }

/* --- footer ------------------------------------------------------- */

footer {
  margin-top: 3rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--hairline);
  font-size: 0.8125rem;
  line-height: 1.5;
  color: var(--ink-muted);
}
footer p { margin-bottom: 0.6rem; }
footer .colophon { word-break: break-all; }

.draft-banner {
  background: var(--draft-bg);
  color: var(--draft-ink);
  font-size: 0.8125rem;
  font-weight: 600;
  text-transform: uppercase;
  text-align: center;
  padding: 0.6rem 1rem;
}
"""


def _chip_active_rules() -> str:
    """Which chip is lit, one selector per level.

    CSS cannot tell that a chip's href names the level that is targeted,
    so the pairing has to be spelled out. It is generated from
    LEVEL_ORDER rather than typed out, so a level added there gets a chip
    that lights up without anyone remembering this block exists. That is
    the same reason the piece list is built from LEVEL_ORDER too: a list
    of levels kept in two places is a list of levels that will disagree.

    Every selector in the group uses :has(), so a browser without it
    drops the whole group and the chips simply stay unlit. Nothing is
    hidden by that, because the rules that hide are :has() rules too.
    """
    selectors = ",\n".join(
        f'.wrap:has(#level-{key}:target) .chip[href="#level-{key}"]'
        for key in (*LEVEL_ORDER, OTHER_LEVEL))
    return (
        "\n" + selectors + " {\n"
        "  color: var(--on-brand);\n"
        "  background: var(--brand);\n"
        "}\n"
    )


STYLESHEET += _chip_active_rules()


# ---------------------------------------------------------------------
# Text to HTML
# ---------------------------------------------------------------------

def _esc(text: str) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def _inline(text: str) -> str:
    """Escape, then honour **bold** and *italic*, as sheet.py does."""
    out = []
    for part in INLINE.split(text or ""):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append(f"<strong>{_esc(part[2:-2])}</strong>")
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append(f"<em>{_esc(part[1:-1])}</em>")
        else:
            out.append(_esc(part))
    return "".join(out)


def _paragraph(text: str) -> str:
    """One block's text, on the lines `blocks.lines` reads in it.

    The printed sheet asks the same function, so a stanza breaks in the
    same places on paper and on a phone, and wrapped prose flows on both.

    Joined before emphasis is applied, so a **span** that happens to
    straddle a wrap still renders as one.
    """
    return "<br>".join(_inline(line) for line in lines(text))


def _render_body(body: str) -> list[str]:
    """A section body as HTML, using the one shared block parser."""
    out: list[str] = []
    open_list = False
    open_quote = False

    def close() -> None:
        nonlocal open_list, open_quote
        if open_list:
            out.append("</ul>")
            open_list = False
        if open_quote:
            out.append("</blockquote>")
            open_quote = False

    for kind, text in blocks(body):
        if kind == "write":
            continue                      # nobody writes on a screen
        if kind == "rule":
            continue                      # §6: no horizontal rules, ever.
        if kind == "bullet":
            if open_quote:
                close()
            if not open_list:
                out.append("<ul>")
                open_list = True
            out.append(f"<li>{_inline(text)}</li>")
            continue
        if kind == "scripture":
            if open_list:
                close()
            if not open_quote:
                out.append('<blockquote class="scripture">')
                open_quote = True
            out.append(f"<p>{_paragraph(text)}</p>")
            continue
        close()
        if kind == "subhead":
            out.append(f'<h3 class="subhead">{_inline(text)}</h3>')
        elif kind == "table":
            head, rows = table_rows(text)
            out.append("<table>")
            if head:
                out.append("<tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr>")
            out += ["<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>"
                    for r in rows]
            out.append("</table>")
        else:
            out.append(f"<p>{_paragraph(text)}</p>")

    close()
    return out


# ---------------------------------------------------------------------
# Page shell
# ---------------------------------------------------------------------

# The head every page carries. The service worker registration is an
# external file rather than an inline script so the Content-Security
# Policy can stay free of 'unsafe-inline'.
#
# The stylesheet's address changes whenever the stylesheet does. A phone
# keeps it for an hour, and on 2026-12-22 a page published with a new icon
# met the old stylesheet, which gave that icon no size: it filled the
# screen. A page can no longer be paired with styling it was not built for.
STYLESHEET_URL = ("/assets/site.css?v="
                  + hashlib.sha256(STYLESHEET.encode("utf-8")).hexdigest()[:12])

HEAD_LINKS = [
    f'<link rel="stylesheet" href="{STYLESHEET_URL}">',
    '<link rel="manifest" href="/manifest.webmanifest">',
    '<link rel="icon" href="/assets/favicon.png" type="image/png">',
    '<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">',
    f'<meta name="theme-color" content="#{THEME_COLOR}">',
    '<meta name="apple-mobile-web-app-capable" content="yes">',
    '<meta name="apple-mobile-web-app-title" content="Sunday School">',
    '<script src="/assets/register-sw.js" defer></script>',
]


# Sized in the markup as well, so it is small even with no stylesheet.
HOME_BAR = ('<nav class="homebar"><a href="/" aria-label="Home">'
            '<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">'
            '<path d="M3 10.5 12 3l9 7.5V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 21v-8h6v8"/>'
            '</svg></a></nav>')

# The horizontal logo: full color on Parchment, gold on Nocturne.
LOGO = ('<div class="logo"><picture>'
        '<source srcset="/assets/logo-gold.png" media="(prefers-color-scheme: dark)">'
        '<img src="/assets/logo.png" width="600" height="85" '
        'alt="St. Paul Lutheran Church, Austin"></picture></div>')


def _shell(title: str, header: list[str], body: list[str], *, draft: bool,
           home: bool = True) -> str:
    banner = ['<div class="draft-banner">Draft proof. Not approved. Do not distribute.</div>'] \
        if draft else []
    return "\n".join([
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(title)}</title>",
        *HEAD_LINKS,
        "</head>",
        "<body>",
        *banner,
        # The logo says St. Paul; this says what the app is. It is the home
        # screen's own heading, and elsewhere the page has one already.
        f'<div class="bar"><div>{HOME_BAR if home else ""}{LOGO}'
        + ('<p class="name">Sunday School</p>' if home else '<h1 class="name">Sunday School</h1>')
        + "</div></div>",
        *header,
        '<div class="wrap">',
        *body,
        # Hidden until beforeinstallprompt fires. See REGISTER_SW.
        '<button class="install" id="install" type="button" hidden>'
        'Add to home screen</button>',
        "</div>",
        "</body>",
        "</html>",
        "",
    ])


def _header(title: str, *, sub: str = "") -> list[str]:
    """A page's title, set plainly on the page."""
    return ['<header class="masthead">', f"<h1>{_esc(title)}</h1>",
            *([f'<p class="sub">{_esc(sub)}</p>'] if sub else []), "</header>"]


def _panel(eyebrow: list, title: str, about: list, *, piece: str = "") -> list[str]:
    """A lesson's title, in the charcoal panel."""
    out = ['<header class="masthead"><div class="panel">',
           '<p class="eyebrow">' + " · ".join(_esc(x) for x in eyebrow if x) + "</p>",
           f"<h1>{_esc(title)}</h1>"]
    if piece:
        out.append(f'<p class="piece">{_esc(piece)}</p>')
    if any(about):
        out.append('<p class="about">' + " · ".join(_inline(str(x)) for x in about if x) + "</p>")
    return [*out, "</div></header>"]


def _short_date(iso: str) -> str:
    """"Sun, Dec 27, 2026", or whatever was there if it is not a date."""
    try:
        d = date.fromisoformat(str(iso))
    except ValueError:
        return str(iso or "")
    return f"{d:%a}, {d:%b} {d.day}, {d.year}"


def _card(top: str, day: str, about: list, *, href: str = "", note: str = "",
          kind: str = "") -> str:
    """One Sunday, or one thing on the reference shelf, as a card."""
    tag, link = ("a", f' href="{_esc(href)}"') if href else ("div", "")
    text = " · ".join(_inline(str(x)) for x in about if x)
    return (f'<{tag} class="card{kind}"{link}>'
            + (f'<span class="top"><span class="date">{_esc(top)}</span>' if top else "")
            + (f'<span class="open">{_esc(note)}</span>' if top and note else "")
            + ("</span>" if top else "")
            + (f'<span class="day">{_esc(day)}</span>' if day else "")
            + (f'<span class="about">{text}</span>' if text else "") + f"</{tag}>")


def _entry_card(e: dict) -> str:
    slug = str(e.get("slug", ""))
    return _card(_short_date(e.get("date", "")) or "No date", e.get("liturgical_day") or slug,
                 [e.get("gospel"), e.get("theme")], href=f"/{slug}/")


def _current(e: dict) -> str:
    """The current lesson: the whole panel is one big button."""
    slug = str(e.get("slug", ""))
    about = "<br>".join(_esc(x) for x in (e.get("date_display"), e.get("gospel")) if x)
    return (f'<a class="panel current" href="/{_esc(slug)}/">'
            '<span class="eyebrow">Current Lesson</span>'
            f'<span class="title">{_esc(e.get("liturgical_day") or slug)}</span>'
            + (f'<span class="about">{about}</span>' if about else "")
            + (f'<span class="piece">{_inline(str(e["theme"]))}</span>' if e.get("theme") else "")
            + '<span class="btn">Open the lesson</span></a>')


def _art_credit(art) -> str | None:
    """The week's artwork credit, whatever shape the field is in.

    Rendered if it is there and skipped if it is not. Nothing here
    invents a caption: an artwork with no credit in `lesson.yml` gets no
    credit line, rather than one this renderer made up.
    """
    if not art:
        return None
    if isinstance(art, str):
        return _esc(art)
    if isinstance(art, dict):
        parts = [str(art[k]) for k in ("title", "artist", "year", "credit")
                 if art.get(k)]
        return _esc(", ".join(parts)) if parts else None
    return None


def _colophon(lesson: Lesson, source_hash: str) -> list[str]:
    """Credits, then the hash.

    The hash is the same string printed in the handout's colophon and
    carried in the app export. Three places, one value: if a page and a
    sheet in someone's hand disagree, these two lines say so without
    anybody reading both documents.
    """
    m = lesson.meta
    out = ["<footer>"]

    for key in ("copyright", "attribution"):
        value = m.get(key)
        if isinstance(value, dict):       # one notice per audience; the full one here
            value = value.get("teacher_guide_notice")
        if value:
            out.append(f"<p>{_inline(str(value))}</p>")

    credit = _art_credit(m.get("art"))
    if credit:
        out.append(f"<p>Artwork: {credit}</p>")

    out.append(f'<p class="colophon">Source {_esc(source_hash)}</p>')
    out.append("</footer>")
    return out


# ---------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------

def piece_filename(piece: Piece) -> str:
    return f"{piece.order:02d}-{piece.id}.html"


def _pdf_name(piece: Piece, draft: bool) -> str:
    return f"{piece.order:02d}-{piece.id}" + ("-DRAFT" if draft else "") + ".pdf"


def _church(lesson: Lesson) -> str:
    return str(lesson.meta.get("church") or "St. Paul Lutheran Church, Austin")


def _day_title(lesson: Lesson) -> str:
    return str(lesson.meta.get("liturgical_day") or lesson.slug)


def _date_display(lesson: Lesson) -> str:
    if lesson.meta.get("date_display"):
        return str(lesson.meta["date_display"])
    day = str(lesson.meta.get("date") or "")
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return day
    return f"{d:%B} {d.day}, {d.year}"


def _level_groups(lesson: Lesson) -> list[tuple[str, str, list[Piece]]]:
    """The Sunday's pieces as (key, heading, pieces), in level order.

    Levels in the order the export standard fixes, then the two all-ages
    pieces, then anything the manifest grows later. Sorting by a known
    order rather than by whatever the filesystem returned is what keeps
    two builds byte-identical.

    The key is what the grade filter anchors on, and it is the level name
    rather than the heading on purpose: a heading is prose and may be
    reworded, and rewording it must not break a bookmark a teacher is
    holding.
    """
    groups: list[tuple[str, str, list[Piece]]] = []
    for level in LEVEL_ORDER:
        pieces = sorted((p for p in lesson.pieces if p.level == level),
                        key=lambda p: p.order)
        if pieces:
            groups.append((level, LEVEL_HEADINGS[level], pieces))

    rest = sorted((p for p in lesson.pieces if p.level not in LEVEL_ORDER),
                  key=lambda p: p.order)
    if rest:
        groups.append((OTHER_LEVEL, "All Ages", rest))

    return groups


def _level_filter(groups: list[tuple[str, str, list[Piece]]], here: str = "", *,
                  podcast: bool = False) -> list[str]:
    """A row of grade chips that narrows the piece list to one level.

    Links and :target, so this costs no JavaScript and works with it off.
    What it buys beyond the click is that the choice is in the URL: a
    superintendent can send the Intermediate teacher the four pieces she
    teaches rather than the page they are all on.

    The chips carry LEVEL_LABELS, which is the short wording the handouts
    and the app export already use, rather than the long LEVEL_HEADINGS
    the group headings carry. Neither is invented here; a level named two
    ways by two files is how a rename ends up half-done.

    One group needs no filter, so a Sunday with one gets none. The
    podcast sits far down the page, so it gets a chip when there is one.
    """
    if len(groups) < 2:
        return []

    chips = [f'<a class="chip" href="#{PIECES_ID}">All pieces</a>']
    for key, heading, _pieces in groups:
        label = LEVEL_LABELS.get(key) or heading
        chips.append(
            f'<a class="chip" href="#level-{_esc(key)}">{_esc(label)}</a>')

    if podcast:
        chips.append(f'<a class="chip" href="#{PODCAST_ID}">Podcast</a>')

    # What the page is already showing, so the row says where you are.
    if here:
        chips.insert(0, f'<span class="chip here">{_esc(here)}</span>')

    return ['<nav class="levelfilter" aria-label="Filter by grade level">',
            *chips,
            "</nav>"]


def _picture(lesson: Lesson, key: str, alt: str, caption: str, *,
             href: str | None = None, small: bool = False) -> list[str]:
    """A picture filed beside the lesson, the same file the sheets print.

    It is served from the handouts, where the build already put it. Without
    `href` it opens by itself, full size, to show a class on a screen.
    Nothing is drawn when the lesson has no picture on file.
    """
    plate = _plate_file(lesson, key)
    if plate is None:
        return []
    src = f"{HANDOUT_ROOT}/{lesson.slug}/{ASSET_DIR}/art/{plate.name}"
    return [f'<figure class="picture{" small" if small else ""}">',
            f'<a href="{_esc(href or src)}"><img src="{_esc(src)}" alt="{_esc(alt)}"></a>',
            f"<figcaption>{_esc(caption)}</figcaption>",
            "</figure>"]


def _plate_title(lesson: Lesson) -> str:
    art = lesson.meta.get("art")
    title = art.get("plate_title") if isinstance(art, dict) else None
    return str(title or "The picture for this Sunday")


def _piece_body(lesson: Lesson, piece: Piece) -> list[str]:
    """A piece's own words and pictures, wherever it is shown."""
    body: list[str] = []
    for text in intro(lesson, piece):
        body.append(f"<p>{_paragraph(text)}</p>")

    if piece.type == "teaching_picture":
        body += _picture(lesson, "art", _plate_title(lesson),
                         PICTURE_CAPTION)
    craft = lesson.meta.get("craft_art")
    if isinstance(craft, dict) and craft.get("piece") == piece.id:
        body += _picture(lesson, "craft_art", "Coloring sheet",
                         COLORING_CAPTION)

    for section in piece.sections:
        body += ['<section>',
                 f'<h2 class="section">{_esc(section.heading)}</h2>',
                 *_render_body(section.body)]
        if section.heading == "The Map" and piece.type in ("student_handout", "craft_page"):
            title = str((lesson.meta.get("map") or {}).get("title") or "The map")
            body += _picture(lesson, "map", title, title)
        body.append("</section>")
    return body


def render_piece(lesson: Lesson, piece: Piece, source_hash: str,
                 *, draft: bool = False) -> str:
    m = lesson.meta
    heading = piece_heading(lesson, piece)
    title = piece.title or heading

    theme = m.get("theme") if m.get("theme_line_active", True) else None
    header = _panel([_date_display(lesson), _day_title(lesson)], heading,
                    [m.get("gospel"), theme], piece=title if title != heading else "")
    body = [f'<a class="backlink" href="/{_esc(lesson.slug)}/#{PIECES_ID}">All the pieces for this Sunday</a>']

    body += _piece_body(lesson, piece)

    # After the piece, never ahead of it: this page is for reading.
    body.append(f'<p class="package"><a href="{HANDOUT_ROOT}/{_esc(lesson.slug)}/'
                f'{_esc(_pdf_name(piece, draft))}">{PDF_LABEL}</a></p>')

    body += _colophon(lesson, source_hash)
    return _shell(f"{title} · {_day_title(lesson)}", header, body, draft=draft)


def _podcast(lesson: Lesson) -> list[str]:
    return [f'<section class="podcast card" id="{PODCAST_ID}">',
            f'<h2 class="section">{_esc(PODCAST_TITLE)}</h2>',
            f"<p>{_esc(PODCAST_NOTE)}</p>",
            f'<audio controls preload="metadata" src="/{_esc(lesson.slug)}/{PODCAST_FILE}"></audio>',
            "</section>"]


def render_sunday(lesson: Lesson, source_hash: str, *, draft: bool = False,
                  podcast: bool = False) -> str:
    """A lesson's landing page. It opens on the Family Take-Home, at Pastor
    Wolfmueller's request (2026-12-22): most who tap a lesson are parents.
    The reading, the notes and every other piece follow on the same page,
    and the chips at the top jump a teacher straight to a class."""
    m = lesson.meta
    groups = _level_groups(lesson)

    home = next((p for p in lesson.pieces if p.type == "family_take_home"), None)
    header = _panel([_date_display(lesson)], _day_title(lesson),
                    [m.get("gospel"), m.get("translation"), m.get("theme")])
    body: list[str] = []

    # At the top, because it is a way past the reading as well as a
    # filter: the piece list sits below the text and the Law and Gospel
    # notes, and a teacher who opened this to find her own handout should
    # not have to scroll through a lesson to reach it. Each chip is an
    # anchor, so it scrolls to the list and narrows it in one tap.
    body += _level_filter(groups, PIECE_LABELS.get(home.type, "") if home else "",
                          podcast=podcast)

    if home:
        body += _piece_body(lesson, home)

    lookers = [p for p in lesson.pieces if p.type == "teaching_picture"]
    body += _picture(
        lesson, "art", _plate_title(lesson), _plate_title(lesson), small=True,
        href=f"/{lesson.slug}/pieces/{piece_filename(lookers[0])}" if lookers else None)

    if m.get("gospel_text"):
        label = f"The Text ({m['translation']})" if m.get("translation") else "The Text"
        body.append(f'<section><h2 class="section">{_esc(label)}</h2>')
        body.append('<blockquote class="scripture">')
        body.append(f"<p>{_paragraph(str(m['gospel_text']))}</p>")
        body.append("</blockquote></section>")

    lg = m.get("law_and_gospel") or {}
    if isinstance(lg, dict) and (lg.get("law") or lg.get("gospel")):
        body.append('<section><h2 class="section">Law and Gospel in This Text</h2>')
        body.append('<div class="lawgospel">')
        for key, label in (("law", "The Law"), ("gospel", "The Gospel")):
            if lg.get(key):
                body += [
                    f'<div class="{key}">',
                    f'<span class="label">{label}</span>',
                    f"<p>{_paragraph(str(lg[key]))}</p>",
                    "</div>",
                ]
        body.append("</div></section>")

    if podcast:
        body += _podcast(lesson)

    body.append('<h2 class="group">The Pieces</h2>')

    body.append(f'<div class="levels" id="{PIECES_ID}">')
    for key, heading, pieces in groups:
        body += [f'<div class="level card" id="level-{_esc(key)}">'
                 f'<h3>{_esc(heading)}</h3>',
                 '<ul class="pieces">']
        for p in pieces:
            # Which piece this is, not what the lesson is called. Every
            # piece in a Sunday carries the lesson's title, so keying the
            # link on the title printed one phrase down the whole list and
            # left a teacher unable to tell their guide from the student
            # sheet standing next to it. PIECE_LABELS is the wording
            # handoff.py and appexport.py already use, so all three agree
            # about what a piece is called.
            name = PIECE_LABELS.get(p.type) or p.title or p.id
            body += [
                "<li>",
                f'<span class="name"><a href="/{_esc(lesson.slug)}/pieces/'
                f'{_esc(piece_filename(p))}">{_esc(name)}</a></span>',
                # PDF only. The DOCX went with the renderer that made it:
                # Core Standards section 4 ends production at a text handoff,
                # and a Word file was a second, editable copy of approved text
                # with nothing holding it to the approved bytes.
                f'<span class="dl"><a href="{HANDOUT_ROOT}/{_esc(lesson.slug)}/'
                f'{_esc(_pdf_name(p, draft))}">PDF</a></span>',
                "</li>",
            ]
        body += ["</ul>", "</div>"]
    body.append("</div>")

    # The lesson first, the files to download after it.
    if home:
        body.append(f'<p class="package"><a href="{HANDOUT_ROOT}/{_esc(lesson.slug)}/'
                    f'{_esc(_pdf_name(home, draft))}">Download the Family Take-Home</a></p>')
    # The whole week in one file, for a teacher who does not want
    # fourteen downloads: every handout, in order, as a single PDF.
    # print_pdf.py puts it together once the sheets are printed.
    body.append(
        f'<p class="package"><a href="{HANDOUT_ROOT}/{_esc(lesson.slug)}/'
        f'{_esc(package.whole_week_name(lesson.slug, draft))}">Download the whole week</a> '
        f'<span class="note">every handout, in one PDF</span></p>')

    body += _colophon(lesson, source_hash)
    return _shell(_day_title(lesson), header, body, draft=draft)


def _page_shell(page: dict, source_hash: str, main: list[str], *, draft: bool,
                church: str) -> str:
    title = str(page["title"])
    header = _header(title, sub=str(page.get("subtitle") or ""))
    body = ['<a class="backlink" href="/reference/">Reference</a>']
    if page.get("intro"):
        body.append(f"<p>{_paragraph(str(page['intro']))}</p>")
    body += main
    body.append("<footer>")
    body += [f"<p>{_inline(str(n))}</p>" for n in page.get("notices") or []]
    body += [f'<p class="colophon">Source {_esc(source_hash)}</p>', "</footer>"]
    return _shell(title, header, body, draft=draft)


def _overview(page: dict, published: list[dict]) -> list[str]:
    """Every Sunday of the year by unit. One with a lesson on the site is a
    link to it, and says what that lesson says; the rest are listed only."""
    by_date = {str(e.get("date", "")): e for e in published}
    out: list[str] = []
    for unit in page["units"]:
        out.append(f'<h2 class="group">{_esc(unit["title"])}</h2>')
        for s in unit["sundays"]:
            e = by_date.get(str(s["date"])) or {}
            out.append(_card(
                _short_date(s["date"]), e.get("liturgical_day") or s["day"],
                [e.get("gospel") or s["gospel"], s.get("note"), e.get("theme") or s.get("theme")],
                href=f'/{e["slug"]}/' if e else "", note="Open" if e else ""))
    return out


def _levels(page: dict) -> list[str]:
    out: list[str] = []
    for level in page["levels"]:
        out += [
            f'<details class="memory" id="level-{_esc(level["level"])}">',
            f'<summary><span class="name">Level {_esc(level["level"])}</span>'
            f'<span class="contents">{_esc(level["contents"])}</span>'
            f'<span class="meta">Reward: {_esc(level["reward"])}</span></summary>',
            '<div class="text">',
            *_render_body(str(level["body"])),
            "</div>",
            "</details>",
        ]
    return out


def render_page(page: dict, source_hash: str, *, published: list[dict] = (),
                draft: bool = False,
                church: str = "St. Paul Lutheran Church, Austin") -> str:
    """A page of the site that belongs to no one Sunday: the overview of the
    year, or the Learn by Heart levels. `page` is its page.yml."""
    kind = page.get("kind")
    if kind == "overview":
        main = _overview(page, list(published))
    elif kind == "levels":
        main = _levels(page)
    else:
        raise ValueError(f"unknown kind of page: {kind!r}")
    return _page_shell(page, source_hash, main, draft=draft, church=church)


def arrange(entries: list[dict], as_of: date) -> tuple[dict | None, list[dict], list[dict]]:
    """(the current lesson, past lessons, future lessons).

    `entries` are the `site-entry.json` files written beside each built
    Sunday, so this reads build output and never `content/`.

    WHY THE DATE IS AN ARGUMENT

    `as_of` is passed in and never read from a clock here. Everything
    under render/ has to produce the same bytes from the same inputs. The
    caller decides what day it is; publish_site.py is where that decision
    lives, because that is where the church's timezone is known.

    WHICH LESSON IS CURRENT

    The Sunday that is coming, and on a Sunday that day's own lesson. Set
    by Pastor Wolfmueller on January 2, 2027: the home page always has the
    next Sunday's lesson up, so a teacher preparing during the week opens
    the site onto what is about to be taught. The lesson just taught moves
    to Past Lessons on Monday, one tap away for a family still using its
    take-home.

    "Coming" means within the next six days. When that Sunday is not on
    the site yet, the one just taught stays rather than the page jumping
    weeks ahead; once it is more than a week old it gives way to the next
    one on the site, so a run of Sundays not on the site cannot leave
    September's lesson current at Christmas. When nothing is coming, the
    last one taught stays.

    Past lessons run newest first, future ones soonest first. A Sunday
    with no date cannot be placed in the year, so it goes last in the past
    rather than being guessed at.
    """
    def key(e: dict) -> tuple[str, str]:
        return (str(e.get("date", "")), str(e.get("slug", "")))

    today = as_of.isoformat()
    week_ahead = (as_of + timedelta(days=6)).isoformat()
    week_ago = (as_of - timedelta(days=7)).isoformat()
    dated = sorted((e for e in entries if str(e.get("date", ""))), key=key)
    undated = sorted((e for e in entries if not str(e.get("date", ""))), key=key)
    past = [e for e in dated if str(e["date"]) < today]
    future = [e for e in dated if str(e["date"]) >= today]

    current = None
    if future and str(future[0]["date"]) <= week_ahead:
        current = future.pop(0)
    elif past and (str(past[-1]["date"]) >= week_ago or not future):
        current = past.pop()
    elif future:
        current = future.pop(0)
    return current, list(reversed(past)) + undated, future


def render_navigation(entries: list[dict], *, as_of: date,
                      pages: list[tuple[str, dict]] = ()) -> dict[str, str]:
    """The home screen and the three it leads to, by the path each is
    served at. `pages` are (slug, page.yml) for the reference shelf."""
    current, past, future = arrange(entries, as_of)

    home = [_current(current)] if current else ["<p>No lessons have been published yet.</p>"]
    home.append('<nav class="program" aria-label="Lessons and reference">')
    home += [f'<a class="wide" href="/{_esc(slug)}/">{_esc(page["title"])}</a>'
             for slug, page in pages if page.get("kind") == "overview"]
    home += ['<a href="/past/">Past Lessons</a>',
             '<a href="/future/">Future Lessons</a>',
             '<a href="/reference/">Reference</a>',
             "</nav>"]

    def screen(title: str, cards: list[str], none: str) -> str:
        return _shell(title, _header(title),
                      cards or [f"<p>{_esc(none)}</p>"], draft=False)

    return {
        "": _shell("Sunday School", [], home,
                   draft=False, home=False),
        "past": screen("Past Lessons", [_entry_card(e) for e in past], "No past lessons yet."),
        "future": screen("Future Lessons", [_entry_card(e) for e in future],
                         "No future lessons are ready yet."),
        "reference": screen("Reference", [
            _card("", str(page["title"]), [page.get("subtitle")], href=f"/{slug}/")
            for slug, page in pages], "Nothing here yet."),
    }


def index_entry(lesson: Lesson, source_hash: str) -> dict:
    """What the front page needs to list this Sunday, and nothing more."""
    m = lesson.meta
    return {
        "slug": lesson.slug,
        "date": str(m.get("date", "")),
        "date_display": _date_display(lesson),
        "liturgical_day": m.get("liturgical_day"),
        "gospel": m.get("gospel"),
        "translation": m.get("translation"),
        "theme": m.get("theme"),
        "source_sha256": source_hash,
        "pieces_count": len(lesson.pieces),
    }


def write(lesson: Lesson, out_dir: Path, source_hash: str,
          *, draft: bool = False, recording: Path | None = None) -> list[Path]:
    d = out_dir / "site"
    pieces_dir = d / "pieces"
    pieces_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []

    # The page offers a player only when the recording is there to play, and
    # the recording travels with the page that offers it.
    podcast = recording is not None and recording.is_file()
    if podcast:
        shutil.copy2(recording, d / PODCAST_FILE)
        written.append(d / PODCAST_FILE)
    else:
        (d / PODCAST_FILE).unlink(missing_ok=True)

    index = d / "index.html"
    index.write_text(render_sunday(lesson, source_hash, draft=draft, podcast=podcast),
                     encoding="utf-8")
    written.append(index)

    for piece in lesson.pieces:
        p = pieces_dir / piece_filename(piece)
        p.write_text(render_piece(lesson, piece, source_hash, draft=draft), encoding="utf-8")
        written.append(p)

    entry = d / "site-entry.json"
    entry.write_text(
        json.dumps(index_entry(lesson, source_hash), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    written.append(entry)

    return written


# ---------------------------------------------------------------------
# The app shell: manifest, service worker, registration
#
# These make the site installable, which is what a reader gets from the
# Base44 app today: an icon on the home screen and something that opens
# without a browser bar. Android's install prompt wants all three of a
# manifest, icons at 192 and 512, and a service worker with a fetch
# handler, so all three are here.
#
# WHAT THIS COSTS
#
# The pages were entirely free of JavaScript, and the Worker's CSP said
# so. Installability is not reachable without a service worker, so that
# property is traded for it. The trade is kept as small as it can be:
# every page still renders completely with JavaScript disabled, the one
# script is an external file so the CSP needs no 'unsafe-inline', and the
# worker only caches. Nothing on the site depends on it running.
# ---------------------------------------------------------------------

def render_manifest() -> str:
    """The web app manifest."""
    return json.dumps({
        "name": APP_NAME,
        "short_name": APP_SHORT_NAME,
        "description": "Weekly Sunday School lessons and handouts.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": f"#{BACKGROUND_COLOR}",
        "theme_color": f"#{THEME_COLOR}",
        "icons": [
            {"src": "/assets/icon-192.png", "sizes": "192x192",
             "type": "image/png", "purpose": "any"},
            {"src": "/assets/icon-512.png", "sizes": "512x512",
             "type": "image/png", "purpose": "any"},
            {"src": "/assets/icon-maskable-192.png", "sizes": "192x192",
             "type": "image/png", "purpose": "maskable"},
            {"src": "/assets/icon-maskable-512.png", "sizes": "512x512",
             "type": "image/png", "purpose": "maskable"},
        ],
    }, indent=2, ensure_ascii=False) + "\n"


REGISTER_SW = """\
/* Registers the service worker, which is the whole of this site's
   JavaScript. Everything renders without it; it adds offline reading and
   makes the site installable. */
if ("serviceWorker" in navigator) {
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/sw.js", { scope: "/" });
  });
}

/* The install offer.

   Chrome stopped showing an add-to-home-screen banner of its own in
   version 76. It fires beforeinstallprompt and leaves the offer to the
   site, so a site that ignores the event is installable only through a
   menu almost nobody opens. That is what the service worker above was
   traded for, and without this it was bought and never spent.

   The button ships hidden and is revealed only when the browser says
   the site can be installed, so it never offers something that would
   do nothing. Safari fires no such event and exposes no install API:
   on iOS the button stays hidden and Share, then Add to Home Screen,
   remains the only path. That is Apple's decision, not a gap here. */
(function () {
  var deferred = null;
  var button = document.getElementById("install");
  if (!button) return;

  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    deferred = event;
    button.hidden = false;
  });

  button.addEventListener("click", function () {
    if (!deferred) return;
    deferred.prompt();
    deferred = null;
    button.hidden = true;
  });

  window.addEventListener("appinstalled", function () {
    deferred = null;
    button.hidden = true;
  });
})();
"""


def render_service_worker(version: str, precache: list[str]) -> str:
    """The service worker, versioned by the content it was built from.

    `version` must be derived from the published bytes, never from a
    clock. A cache keyed on build time would evict itself on every
    publish whether or not anything changed, and a cache keyed on nothing
    would serve last week's lesson forever. Keyed on the content, the
    cache turns over exactly when the content does.

    Pages are network-first so a republished Sunday reaches a reader who
    has signal. Handouts are never cached: a year of PDFs would fill a
    phone, and they are what the browser's own download is for.
    """
    return (
        "/* Generated by tools/stpaul/render/site.py. Do not edit. */\n"
        f'const CACHE = "stpaul-{version}";\n'
        f"const PRECACHE = {json.dumps(precache, indent=2)};\n"
        """
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      // Individually, so one missing object cannot fail the whole install.
      .then((c) => Promise.all(PRECACHE.map((u) => c.add(u).catch(() => null))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// Handouts and archives are large and are what a download is for. A
// recording is larger still, and a phone asks for it in parts, which a
// cache cannot hold.
const NEVER_CACHE = /\\.(?:pdf|docx|zip|m4a)$/i;

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (NEVER_CACHE.test(url.pathname)) return;

  const isPage = req.mode === "navigate" ||
                 (req.headers.get("Accept") || "").includes("text/html");

  if (isPage) {
    // Network first: a reader with signal must see a republished Sunday.
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req).then((hit) => hit || caches.match("/")))
    );
    return;
  }

  // Everything else (the stylesheet, the icons, the manifest) is small,
  // versioned with the cache, and safe to serve from it first.
  event.respondWith(
    caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy));
      }
      return res;
    }))
  );
});
"""
    )
