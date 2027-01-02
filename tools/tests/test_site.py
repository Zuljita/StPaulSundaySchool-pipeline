"""Tests for the public site.

The site is a renderer, not an export, and everything below is a way of
holding it to that. An export is handed to another system that re-derives
a reading of it, and the last time that happened 5 of 12 pieces never
arrived and 0 of the 7 that did matched the print. A renderer cannot
drift from its siblings, but only while three things stay true:

  * it reads the same blocks the DOCX and PDF renderers read,
  * it is a pure function of the approved bytes, and
  * it escapes every one of those bytes before a browser sees them.

The third one is new with this renderer and it is the one with teeth.
DOCX and PDF are read by Word and by a viewer; HTML is read by a browser
on a public origin, and curriculum text has carried raw markup before now
(`import_app.detag` exists because the app served `<sup>` tags inside
verse text). A missed escape there is not a typographic bug.

Run:  python -m unittest discover -s tools/tests -v
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
import datetime as _dt
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURE_STANDARDS = Path(__file__).resolve().parent / "data" / "standards"
ROOT = Path(__file__).resolve().parents[2]
RENDER_DIR = ROOT / "tools" / "stpaul" / "render"
WORKER = ROOT / "services" / "site" / "worker.js"
APPROVAL_WORKER = ROOT / "services" / "approval" / "worker.js"

from stpaul import approval, hashing
from stpaul.model import load_lesson
from stpaul.render import blocks as blocks_mod
from stpaul.render import handoff, package, sheet, site

SLUG = "2026-01-04-test"

LESSON_YML = """\
sunday: 2026-01-04-test
date: 2026-01-04
date_display: "January 4, 2026"
liturgical_day: "Test Sunday"
status: draft
gospel: "Luke 1:1-4"
translation: ESV
theme: "A theme line, identical on every piece."
gospel_text: |-
  Inasmuch as many have taken in hand to set in order a narrative.
law_and_gospel:
  law: "The law accuses."
  gospel: "Christ answers it."
copyright: "Scripture quotations are from the ESV(R) Bible."
attribution: "Built for St. Paul Lutheran Church."
"""

# Deliberately hostile: a heading and a body carrying the characters a
# browser treats as markup, in the shapes curriculum text actually takes.
PIECE = """\
---
piece: family-take-home
type: family_take_home
level: all
order: 1
---

# Family Take-Home

## What They Heard <script>alert(1)</script>

A retelling with <b>tags</b>, an & ampersand, and a "quoted" phrase.

Ask it out loud: <img src=x onerror=alert(1)>

## A Word for the Parents

**Opening.** Sign of the cross.

- First thing
- Second thing

> Quoted Scripture, set apart.

### A subhead inside the section

*Gently*, and then plainly.
"""

SECOND_PIECE = """\
---
piece: prek-teacher-guide
type: teacher_guide
level: pre_k
order: 3
---

# Pre-K Teacher's Guide

## What You Need

A card and a crayon.
"""

# A second Pre-K piece, deliberately carrying the *same* title as the one
# above. That is the shape real content takes: every piece in a Sunday is
# titled after the lesson, so a list keyed on titles shows one phrase
# repeated and cannot say which piece is which.
THIRD_PIECE = """\
---
piece: prek-student-handout
type: student_handout
level: pre_k
order: 4
---

# Pre-K Teacher's Guide

## Draw

A candle, and someone you would tell about it.
"""


def build_lesson(tmp: Path) -> tuple[Path, str]:
    """Write the fixture Sunday and return (content_dir, hash)."""
    content = tmp / "content"
    (content / SLUG / "pieces").mkdir(parents=True)
    (content / SLUG / "lesson.yml").write_text(LESSON_YML, encoding="utf-8")
    (content / SLUG / "pieces" / "01-family-take-home.md").write_text(
        PIECE, encoding="utf-8")
    (content / SLUG / "pieces" / "03-prek-teacher-guide.md").write_text(
        SECOND_PIECE, encoding="utf-8")
    digest, _ = hashing.content_hash(content / SLUG)
    return content, digest


class SiteRenderTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-site-"))
        self.content, self.digest = build_lesson(self.tmp)
        self.lesson = load_lesson(SLUG, content_dir=self.content)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def written(self, *, draft=False) -> dict[str, str]:
        out = self.tmp / ("draft" if draft else "dist")
        paths = site.write(self.lesson, out, self.digest, draft=draft)
        return {p.relative_to(out).as_posix(): p.read_text(encoding="utf-8")
                for p in paths}

    # -- escaping ------------------------------------------------------

    def test_markup_in_a_body_never_reaches_the_page_as_markup(self):
        """The one failure mode a print renderer does not have."""
        html = self.written()["site/pieces/01-family-take-home.html"]
        self.assertNotIn("<script>", html)
        self.assertNotIn("<b>tags</b>", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&lt;b&gt;tags&lt;/b&gt;", html)
        self.assertIn("&amp;", html)

    def test_markup_in_a_heading_never_reaches_the_page_as_markup(self):
        """Headings go through a different path than bodies, so test both."""
        html = self.written()["site/pieces/01-family-take-home.html"]
        heading = re.search(r'<h2 class="section">(.*?)</h2>', html, re.S)
        self.assertIsNotNone(heading, "no section heading was rendered")
        self.assertNotIn("<script>", heading.group(1))
        self.assertIn("&lt;script&gt;", heading.group(1))

    def test_every_page_escapes_every_angle_bracket_it_did_not_write(self):
        """Count tags rather than trust a spot check.

        Every `<` in the output must open a tag this renderer emitted.
        Anything else is content that got through unescaped.
        """
        allowed = re.compile(
            r"</?(?:!doctype|html|head|meta|title|link|script|body|div|p|h1|h2|h3|"
            r"a|span|ul|li|strong|em|br|blockquote|footer|button|nav|svg|path|header|section|img|figure|figcaption|picture|source)\b[^<]*?>",
            re.I)
        for name, html in self.written().items():
            if not name.endswith(".html"):
                continue
            stripped = allowed.sub("", html)
            self.assertNotIn("<", stripped,
                             f"{name} carries a '<' this renderer did not emit")

    # -- the hash ------------------------------------------------------

    def test_every_page_carries_the_source_hash(self):
        """The colophon is how a page and a sheet are compared."""
        for name, html in self.written().items():
            if name.endswith(".html"):
                self.assertIn(self.digest, html,
                              f"{name} carries no source hash")

    def test_the_hash_is_the_one_the_handouts_carry(self):
        """Not a hash of the page: a hash of the approved content."""
        html = self.written()["site/index.html"]
        current, _ = hashing.content_hash(self.content / SLUG)
        self.assertIn(current, html)

    # -- determinism ---------------------------------------------------

    def test_two_renders_are_byte_identical(self):
        a = site.render_sunday(self.lesson, self.digest)
        b = site.render_sunday(self.lesson, self.digest)
        self.assertEqual(a, b)

        piece = self.lesson.pieces[0]
        self.assertEqual(site.render_piece(self.lesson, piece, self.digest),
                         site.render_piece(self.lesson, piece, self.digest))

    def test_two_writes_are_byte_identical(self):
        first = self.written()
        second = {k: v for k, v in self.written().items()}
        self.assertEqual(first, second)

    def test_piece_order_does_not_depend_on_the_filesystem(self):
        """Reversing the on-disk order must not reorder the page."""
        html = self.written()["site/index.html"]
        lesson = load_lesson(SLUG, content_dir=self.content)
        lesson.pieces.reverse()
        again = site.render_sunday(lesson, self.digest)
        self.assertEqual(html, again)

    # -- drafts --------------------------------------------------------

    def test_a_draft_says_so_on_every_page(self):
        for name, html in self.written(draft=True).items():
            if name.endswith(".html"):
                self.assertIn("draft-banner", html, f"{name} is not marked draft")
                self.assertIn("Not approved", html)

    def test_a_release_carries_no_draft_marking(self):
        for name, html in self.written().items():
            if name.endswith(".html"):
                self.assertNotIn("draft-banner", html)

    def test_a_draft_links_at_the_files_the_build_actually_wrote(self):
        """build.py suffixes draft handouts with -DRAFT; the links must too."""
        html = self.written(draft=True)["site/index.html"]
        self.assertIn("01-family-take-home-DRAFT.pdf", html)
        release = self.written()["site/index.html"]
        self.assertIn("01-family-take-home.pdf", release)
        self.assertNotIn("-DRAFT", release)

    # -- structure -----------------------------------------------------

    def test_a_page_exists_for_every_piece(self):
        names = set(self.written())
        for piece in self.lesson.pieces:
            self.assertIn(f"site/pieces/{site.piece_filename(piece)}", names)

    def test_the_piece_list_names_the_kind_not_the_lesson(self):
        """A teacher opening a Sunday has to tell their guide from the
        student sheet sitting next to it. Both are titled after the
        lesson, so a list keyed on the title reads as the same words twice
        and answers nothing.
        """
        (self.content / SLUG / "pieces" / "04-prek-student-handout.md").write_text(
            THIRD_PIECE, encoding="utf-8")
        lesson = load_lesson(SLUG, content_dir=self.content)
        html = site.render_sunday(lesson, self.digest)

        names = [unescape(m) for m in re.findall(
            r'<span class="name">\s*<a[^>]*>(.*?)</a>', html, re.S)]

        self.assertEqual(names, ["Teacher's Guide", "Student Handout",
                                 "Family Take-Home"])
        self.assertEqual(len(names), len(set(names)),
                         f"two pieces share a label: {names}")

    def test_the_index_entry_carries_what_the_front_page_lists(self):
        entry = json.loads(self.written()["site/site-entry.json"])
        self.assertEqual(entry["slug"], SLUG)
        self.assertEqual(entry["source_sha256"], self.digest)
        self.assertEqual(entry["pieces_count"], len(self.lesson.pieces))

    # -- what the front page puts first --------------------------------

    ENTRIES = [
        {"slug": "2026-09-13-a", "date": "2026-09-13", "liturgical_day": "Taught"},
        {"slug": "2026-09-20-b", "date": "2026-09-20", "liturgical_day": "InUse"},
        {"slug": "2026-09-27-c", "date": "2026-09-27", "liturgical_day": "Coming"},
    ]

    def names(self, as_of, entries=None):
        current, past, future = site.arrange(entries or self.ENTRIES, as_of)
        name = lambda e: e["liturgical_day"]
        return name(current), [name(e) for e in past], [name(e) for e in future]

    def test_the_coming_sunday_is_current_and_the_others_are_filed(self):
        self.assertEqual(self.names(_dt.date(2026, 9, 23)),
                         ("Coming", ["InUse", "Taught"], []))

    def test_the_home_page_always_has_the_next_sunday_up(self):
        """Set by Pastor Wolfmueller, January 2, 2027. From Monday the
        coming Sunday is current, and it stays current through its own day.
        """
        for day in range(21, 28):            # Monday through the Sunday
            as_of = _dt.date(2026, 9, day)
            self.assertEqual(self.names(as_of)[0], "Coming", f"as_of {as_of}")
        self.assertEqual(self.names(_dt.date(2026, 9, 20))[0], "InUse",
                         "a Sunday did not show its own lesson")

    def test_the_sunday_just_taught_stays_until_the_next_one_is_up(self):
        """An approval can arrive late in the week. Until it does, the
        page keeps the lesson just taught and does not jump weeks ahead."""
        entries = self.ENTRIES[:2] + [{"slug": "2026-10-18-e", "date": "2026-10-18",
                                       "liturgical_day": "Far"}]
        for day in range(21, 28):            # the week after InUse, 9/27 not up
            as_of = _dt.date(2026, 9, day)
            self.assertEqual(self.names(as_of, entries)[0], "InUse", f"as_of {as_of}")
        self.assertEqual(self.names(_dt.date(2026, 9, 28), entries)[0], "Far",
                         "a lesson more than a week old was still current")

    def test_after_a_gap_the_next_lesson_is_current_not_an_old_one(self):
        later = self.ENTRIES + [{"slug": "2026-12-27-d", "date": "2026-12-27",
                                 "liturgical_day": "Next"}]
        self.assertEqual(self.names(_dt.date(2026, 12, 22), later),
                         ("Next", ["Coming", "InUse", "Taught"], []))
        self.assertEqual(self.names(_dt.date(2027, 6, 1), later)[0], "Next",
                         "with nothing coming, the last one taught stays")

    def test_an_undated_sunday_goes_last_rather_than_being_guessed_at(self):
        entries = self.ENTRIES + [{"slug": "no-date", "liturgical_day": "Undated"}]
        self.assertEqual(self.names(_dt.date(2026, 9, 23), entries)[1],
                         ["InUse", "Taught", "Undated"])

    def navigation(self, **k):
        # The Wednesday before InUse: one taught, one coming, one after that.
        return site.render_navigation(self.ENTRIES, as_of=_dt.date(2026, 9, 16), **k)

    def test_the_home_screen_leads_to_the_lesson_and_three_places(self):
        nav = self.navigation(pages=[("a-page", {"title": "A <page>", "subtitle": "Sub"})])
        self.assertEqual(sorted(nav), ["", "future", "past", "reference"])
        home = nav[""]
        spots = [home.index(x) for x in ('class="panel current" href="/2026-09-20-b/"', 'href="/past/"',
                                         'href="/future/"', 'href="/reference/"')]
        self.assertEqual(spots, sorted(spots))
        self.assertNotIn("a-page", home)
        self.assertIn("/2026-09-13-a/", nav["past"])
        self.assertIn("/2026-09-27-c/", nav["future"])
        self.assertIn('href="/a-page/"><span class="day">A &lt;page&gt;<', nav["reference"])
        self.assertEqual(nav, self.navigation(pages=[("a-page", {"title": "A <page>",
                                                                "subtitle": "Sub"})]))

    def test_every_page_but_home_opens_with_the_way_home(self):
        nav = self.navigation()
        self.assertIn('<h1 class="name">Sunday School</h1>', nav[""])
        self.assertNotIn('class="homebar"', nav.pop(""))
        for html in (*(h for n, h in self.written().items() if n.endswith(".html")),
                     *nav.values()):
            body = html[html.index("<body>"):]
            self.assertLess(body.index('class="homebar"'), body.index("<header"))
            self.assertIn('<p class="name">Sunday School</p>', body)
            self.assertIn('<a href="/" aria-label="Home"><svg width="20" height="20"', body)

    def test_a_page_never_meets_a_stylesheet_it_was_not_built_with(self):
        """A phone kept the old stylesheet for an hour, and the new house
        icon, which only the new one gave a size, filled the screen."""
        digest = hashlib.sha256(site.STYLESHEET.encode("utf-8")).hexdigest()
        self.assertEqual(site.STYLESHEET_URL, f"/assets/site.css?v={digest[:12]}")
        for html in self.navigation().values():
            self.assertIn(f'href="{site.STYLESHEET_URL}"', html)

    def test_a_lesson_opens_on_the_family_take_home(self):
        home = next(p for p in self.lesson.pieces if p.type == "family_take_home")
        words = "\n".join(site._piece_body(self.lesson, home))
        self.assertIn('class="section"', words)
        sunday = site.render_sunday(self.lesson, self.digest)
        self.assertIn(words, sunday)
        self.assertLess(sunday.index(words), sunday.index("The Text"))
        self.assertLess(sunday.index("The Text"), sunday.index('id="pieces"'))
        self.assertIn(words, site.render_piece(self.lesson, home, self.digest))

    def test_the_lesson_comes_before_its_downloads(self):
        sunday = site.render_sunday(self.lesson, self.digest)
        self.assertLess(sunday.rindex("/pieces/"), sunday.index("-whole-week.pdf"))
        self.assertNotIn(".zip", sunday, "the page still offers an archive")
        self.assertLess(sunday.rindex("</section>"), sunday.index(".pdf"))
        for p in self.lesson.pieces:
            html = site.render_piece(self.lesson, p, self.digest)
            self.assertLess(html.rindex('<h2 class="section">'), html.index(".pdf"))

    def test_an_empty_site_says_so_rather_than_breaking(self):
        nav = site.render_navigation([], as_of=_dt.date(2026, 9, 23))
        self.assertIn("No lessons", nav[""])
        self.assertIn("No future lessons", nav["future"])

    def test_no_artwork_credit_is_invented(self):
        """A missing credit gets no line, not one this renderer wrote."""
        self.assertIsNone(site._art_credit(None))
        self.assertIsNone(site._art_credit({}))
        self.assertEqual(site._art_credit({"title": "Sower", "artist": "van Gogh"}),
                         "Sower, van Gogh")


class OneBlockParserTestCase(unittest.TestCase):
    """Every renderer must read a body the same way.

    This is the drift the whole project is about, in miniature. If the
    site decided a line was a paragraph while the printed sheet decided it
    was a bullet, both would be self-consistent, both would look fine, and
    the handout in a teacher's hand would differ from the page on their
    phone with nothing to say so.
    """

    def test_all_renderers_share_one_function(self):
        self.assertIs(sheet.blocks, blocks_mod.blocks)
        self.assertIs(site.blocks, blocks_mod.blocks)

    def test_the_parser_still_classifies_what_the_standard_names(self):
        body = ("A paragraph.\n\n"
                "- a bullet\n- another\n\n"
                "> quoted scripture\n\n"
                "### a subhead\n\n"
                "---")
        self.assertEqual(
            [kind for kind, _ in blocks_mod.blocks(body)],
            ["body", "bullet", "bullet", "scripture", "subhead", "rule"])

    def test_a_soft_wrap_is_not_a_line_break(self):
        """The bug this test was written for.

        A newline inside a Markdown paragraph is a soft wrap. reportlab
        collapses it inside a Paragraph and a newline inside a Word run is
        not a break either, so both printed handouts set the paragraph as
        flowing prose. The site emitted <br> and broke the line where the
        author's editor happened to wrap, which is the same approved
        sentence laid out two ways.
        """
        html = "\n".join(site._render_body(
            "Jesus was twelve. His parents lost Him for three days\n"
            "and found Him in the temple."))
        self.assertNotIn("<br", html)
        self.assertIn("for three days and found Him", html)

    def test_emphasis_survives_a_soft_wrap(self):
        html = "\n".join(site._render_body("A **bold phrase\nacross a wrap** here."))
        self.assertIn("<strong>bold phrase across a wrap</strong>", html)

    def test_the_site_sets_the_same_words_the_print_renderers_set(self):
        """Compare against the block text itself, not against a fixture.

        Every renderer is handed the same (kind, text) pairs. Whatever the
        site does to that text, the words and their order must come out
        the way the print renderers lay them out: soft wraps collapsed to
        single spaces, nothing dropped and nothing added.
        """
        tmp = Path(tempfile.mkdtemp(prefix="stpaul-site-"))
        try:
            content, digest = build_lesson(tmp)
            lesson = load_lesson(SLUG, content_dir=content)
            for piece in lesson.pieces:
                html = site.render_piece(lesson, piece, digest)
                plain = re.sub(r"<[^>]+>", "", html)
                plain = re.sub(r"\s+", " ", unescape(plain))
                for section in piece.sections:
                    for kind, text in blocks_mod.blocks(section.body):
                        if kind == "rule":
                            continue
                        # What reportlab and Word both make of this block.
                        want = re.sub(r"\s+", " ", re.sub(r"\*+", "", text)).strip()
                        self.assertIn(want, plain,
                                      f"the site does not set this block the way "
                                      f"the handouts do: {want!r}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_horizontal_rules_reach_no_renderer_output(self):
        """§6: no horizontal rules anywhere, including Markdown's."""
        html = "\n".join(site._render_body("A line.\n\n---\n\nAnother line."))
        self.assertNotIn("<hr", html)
        self.assertIn("A line.", html)
        self.assertIn("Another line.", html)


class DeterminismTestCase(unittest.TestCase):
    """No renderer may consult a clock, a network or a random source.

    CLAUDE.md states this as a rule. A rule enforced by remembering it is
    the exact failure this repository was built after, so it is enforced
    here instead: two builds of the same approved bytes produce the same
    files, and that is only true if nothing under render/ can vary.

    `brand.py` imports `datetime.date` legitimately, because which palette
    a piece uses is a function of the *lesson's* date. The calls below are
    what is forbidden, not the import.
    """

    FORBIDDEN = [
        (r"\.now\s*\(", "a wall clock"),
        (r"\.today\s*\(", "today's date"),
        (r"\btime\.time\s*\(", "a wall clock"),
        (r"\brandom\.", "a random source"),
        (r"\buuid\b", "a random source"),
        (r"\burllib\b", "the network"),
        (r"\brequests\b", "the network"),
        (r"\bsocket\b", "the network"),
        (r"\bsubprocess\b", "another program"),
    ]

    def test_no_renderer_reads_a_clock_a_network_or_a_random_source(self):
        for path in sorted(RENDER_DIR.glob("*.py")):
            src = path.read_text(encoding="utf-8")
            # Prose about the rule is not a violation of it.
            code = "\n".join(l for l in src.splitlines()
                             if not l.lstrip().startswith("#"))
            code = re.sub(r'""".*?"""', "", code, flags=re.S)
            for pattern, what in self.FORBIDDEN:
                self.assertIsNone(
                    re.search(pattern, code),
                    f"{path.name} reaches for {what}. Renderers run below the "
                    f"freeze line and must be a pure function of the approved "
                    f"bytes; build.py records the build time in "
                    f"BUILD-PROVENANCE.json, outside the rendered files.")

    def test_the_only_script_is_the_service_worker_registration(self):
        """The site had no JavaScript at all, and now has exactly one file.

        That was traded deliberately: Android will not offer to install a
        site with no service worker, and installing is the thing the
        Base44 app gives a reader today. The trade is held to its
        smallest shape, and this test is what holds it there.

          * no inline script, so the CSP needs no 'unsafe-inline',
          * no event handlers and no javascript: URLs,
          * one external source, and only the registration file.

        The fixture deliberately contains `<img src=x onerror=alert(1)>`
        as curriculum text. Finding that string in the output is correct:
        it means the escaping worked. What must not exist is an event
        handler inside a tag this renderer emitted.
        """
        handler = re.compile(r"\son\w+\s*=", re.I)
        tmp = Path(tempfile.mkdtemp(prefix="stpaul-site-"))
        try:
            content, digest = build_lesson(tmp)
            lesson = load_lesson(SLUG, content_dir=content)
            for path in site.write(lesson, tmp / "dist", digest):
                if path.suffix != ".html":
                    continue
                html = path.read_text(encoding="utf-8")

                for tag in re.findall(r"<[^>]*>", html):
                    self.assertIsNone(handler.search(tag),
                                      f"{path.name} emits an event handler: {tag}")
                    self.assertNotIn("javascript:", tag.lower())

                scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.S | re.I)
                self.assertEqual(len(scripts), 1,
                                 f"{path.name} has {len(scripts)} script tags; "
                                 f"exactly one is allowed")
                attrs, inline = scripts[0]
                self.assertEqual(inline.strip(), "",
                                 "an inline script would force 'unsafe-inline' "
                                 "into the Content-Security-Policy")
                src = re.search(r'src="([^"]+)"', attrs)
                self.assertIsNotNone(src, "the script must be an external file")
                self.assertEqual(src.group(1), "/assets/register-sw.js")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_install_button_never_offers_what_the_browser_will_not_do(self):
        """It ships hidden and only the script reveals it.

        Chrome fires beforeinstallprompt when a site can actually be
        installed; a button shown before that, or on a browser that never
        fires it, is a button that does nothing when pressed. Safari is
        exactly that browser, so on iOS this must stay invisible and
        Share, then Add to Home Screen, remains the path.

        With JavaScript off the button is equally inert and equally
        hidden, which is the property the whole no-script budget exists
        to protect.
        """
        tmp = Path(tempfile.mkdtemp(prefix="stpaul-site-"))
        try:
            content, digest = build_lesson(tmp)
            lesson = load_lesson(SLUG, content_dir=content)
            for path in site.write(lesson, tmp / "dist", digest):
                if path.suffix != ".html":
                    continue
                html = path.read_text(encoding="utf-8")
                tag = re.search(r"<button\b[^>]*>", html)
                self.assertIsNotNone(tag, f"{path.name} has no install button")
                self.assertIn("hidden", tag.group(0),
                              f"{path.name} shows the install button before "
                              f"the browser has offered")
                self.assertIsNone(
                    re.search(r"\son\w+\s*=", tag.group(0)),
                    "the button must take its listener from the one script, "
                    "not an inline handler")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        self.assertIn("beforeinstallprompt", site.REGISTER_SW,
                      "nothing reveals the button, so it can never appear")
        self.assertIn("appinstalled", site.REGISTER_SW,
                      "the offer must go away once it has been taken")

    def test_the_pages_still_read_with_javascript_off(self):
        """The worker is an addition, never a dependency.

        Everything a reader needs is in the HTML: if the script never
        runs, the only thing lost is offline reading.
        """
        tmp = Path(tempfile.mkdtemp(prefix="stpaul-site-"))
        try:
            content, digest = build_lesson(tmp)
            lesson = load_lesson(SLUG, content_dir=content)
            html = site.render_piece(lesson, lesson.pieces[0], digest)
            body = html[html.index("<body>"):]
            self.assertNotIn("<script", body,
                             "no script in the body, so nothing renders through one")
            self.assertIn("What They Heard", body)
            self.assertIn(digest, body)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class GradeFilterTestCase(unittest.TestCase):
    """The grade filter narrows the piece list to one level.

    It is links and :target rather than script, so what is tested here is
    mostly that it stays that way: the site is allowed exactly one
    JavaScript file, and the reason the filter hides with CSS instead of
    removing with JavaScript is that every piece must still be in the
    page for a reader who has neither.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-site-"))
        self.content, self.digest = build_lesson(self.tmp)
        self.lesson = load_lesson(SLUG, content_dir=self.content)
        self.html = site.render_sunday(self.lesson, self.digest)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _chips(self) -> list[str]:
        nav = re.search(r'<nav class="levelfilter".*?</nav>', self.html, re.S)
        self.assertIsNotNone(nav, "the Sunday page has no grade filter")
        return re.findall(r'href="(#[^"]+)"', nav.group(0))

    def test_a_chip_is_offered_for_every_level_the_sunday_has(self):
        groups = site._level_groups(self.lesson)
        self.assertGreater(len(groups), 1, "fixture needs two levels to filter")
        expected = [f"#{site.PIECES_ID}"] + [f"#level-{k}" for k, _, _ in groups]
        self.assertEqual(self._chips(), expected)

    def test_no_chip_points_at_an_anchor_the_page_does_not_have(self):
        """A chip onto a missing id filters nothing and says nothing."""
        ids = set(re.findall(r'id="([^"]+)"', self.html))
        for href in self._chips():
            self.assertIn(href.lstrip("#"), ids,
                          f"{href} is a chip onto an id no element carries")

    def test_filtering_hides_pieces_without_removing_them(self):
        """Every piece stays in the page whatever the filter is set to.

        CSS hides; it does not delete. That is the property that keeps a
        printed page, a reader with an old browser and a search engine
        seeing all twelve pieces rather than one level of them.
        """
        for piece in self.lesson.pieces:
            self.assertIn(site.piece_filename(piece), self.html,
                          f"{piece.id} is not on the Sunday page at all")

    def test_the_filter_is_links_and_carries_no_script(self):
        nav = re.search(r'<nav class="levelfilter".*?</nav>', self.html, re.S)
        self.assertNotIn("<script", nav.group(0))
        self.assertIsNone(re.search(r"\son\w+\s*=", nav.group(0)),
                          "the filter must not grow an event handler")
        self.assertEqual(self.html.count("<script"), 1,
                         "the filter added a second script to the page")

    def test_a_sunday_with_one_level_gets_no_filter(self):
        """Nothing to choose between, so nothing to choose from."""
        groups = [("pre_k", "Pre-K & Kindergarten", list(self.lesson.pieces))]
        self.assertEqual(site._level_filter(groups), [])

    def test_a_chip_is_named_the_way_the_handouts_name_the_level(self):
        """The wording is LEVEL_LABELS, not a third spelling.

        CLAUDE.md: do not change what a thing is called in one place
        only. A chip reading "Middle School" over a group reading
        something else is the small version of that.
        """
        nav = re.search(r'<nav class="levelfilter".*?</nav>', self.html, re.S)
        named = dict(re.findall(r'href="#level-([^"]+)">([^<]*)</a>',
                                nav.group(0)))
        for key, heading, _pieces in site._level_groups(self.lesson):
            expected = handoff.LEVEL_LABELS.get(key) or heading
            self.assertEqual(unescape(named[key]), expected,
                             f"the {key} chip is not named {expected!r}")

    def test_the_chosen_level_outranks_the_rule_that_hides_the_others(self):
        """Both filter rules carry the :has() prefix, and must keep it.

        Dropping it from the second reads like a tidy-up and is not.
        `.levels:has(> .level:target) > .level` scores (0,4,0); a bare
        `.levels > .level:target` scores (0,3,0), so the hide would beat
        the show and every level would disappear at once. A filtered page
        rendered with nothing on it, in a real browser, before this line
        was written.

        Specificity is not visible to a renderer test, so what is checked
        is the shape the browser was verified against.
        """
        self.assertIn(".levels:has(> .level:target) > .level {",
                      site.STYLESHEET, "the rule that hides the other levels")
        self.assertIn(".levels:has(> .level:target) > .level:target {",
                      site.STYLESHEET,
                      "the rule that shows the chosen level must keep its "
                      ":has() prefix or it loses to the one above")

    def test_two_renders_of_the_filter_are_byte_identical(self):
        again = site.render_sunday(self.lesson, self.digest)
        self.assertEqual(self.html, again)


class PaletteTestCase(unittest.TestCase):
    """Dark mode is a token swap, and that only holds if every colour is
    a token.

    The draft banner is why this is a test and not a habit. It wrote
    `color: #fff` literally over `background: var(--red)`. In light that
    is white on #a81818 and measures 7.5:1. In dark, --red lightens to
    #ff8a8a so it can still be read as ink on a dark page, the literal
    white does not move with it, and the pair measures 2.3:1: under the
    4.5:1 floor, on the one banner whose whole job is to say "Draft
    proof. Not approved. Do not distribute."

    Nobody reads a stylesheet in two palettes at once, so the shape of
    that bug is checked as well as the instance.
    """

    AA_NORMAL = 4.5

    # Every place the stylesheet sets ink on a filled background, as
    # (what it is, ink token, background token). A pair listed here is
    # checked in both palettes; a pair not listed is not checked at all,
    # so a new filled block belongs in this list.
    PAIRS = [
        ("the draft banner", "--draft-ink", "--draft-bg"),
        ("text on the page", "--ink", "--surface"),
        ("small print on the page", "--ink-muted", "--surface"),
        ("a link on the page", "--brand", "--surface"),
        ("a tile, a chip or a card", "--ink", "--raised"),
        ("small print on a card", "--ink-muted", "--raised"),
        ("a lesson's name on a card", "--brand", "--raised"),
        ("a hovered card", "--brand", "--control"),
        ("small print on a hovered card", "--ink-muted", "--control"),
        ("the panel's text", "--on-panel", "--panel"),
        ("the panel's title", "--apricot", "--panel"),
        ("the button in the panel", "--on-control", "--control"),
        ("a download button, and the chip you are on", "--on-brand", "--brand"),
        ("the Law's label", "--crimson", "--surface"),
    ]

    @staticmethod
    def _luminance(colour: str) -> float:
        """WCAG 2.1 relative luminance of a hex colour."""
        h = colour.strip().lstrip("#")
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        channels = []
        for i in (0, 2, 4):
            c = int(h[i:i + 2], 16) / 255
            channels.append(c / 12.92 if c <= 0.04045
                            else ((c + 0.055) / 1.055) ** 2.4)
        r, g, b = channels
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    @classmethod
    def _contrast(cls, fg: str, bg: str) -> float:
        a, b = cls._luminance(fg), cls._luminance(bg)
        hi, lo = max(a, b), min(a, b)
        return (hi + 0.05) / (lo + 0.05)

    @staticmethod
    def _palettes() -> tuple[dict, dict]:
        """The light tokens, and the dark ones resolved over them.

        Dark redefines only what it changes, which is the point of the
        swap and also how a pair can come apart: inherit the background
        and override the ink, or the reverse, and the two stop agreeing.
        Resolving the way the cascade does is what makes that visible.
        """
        css = site.STYLESHEET
        dark_at = css.index("@media (prefers-color-scheme: dark)")
        light: dict[str, str] = {}
        dark: dict[str, str] = {}
        for block in re.finditer(r":root[^{]*\{([^{}]*)\}", css, re.S):
            into = dark if block.start() > dark_at else light
            into.update(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block.group(1)))
        self_check = light and dark
        assert self_check, "the stylesheet no longer has two :root blocks"
        return light, {**light, **dark}

    def test_every_filled_block_is_legible_in_both_palettes(self):
        for name, palette in zip(("light", "dark"), self._palettes()):
            for what, ink_token, bg_token in self.PAIRS:
                for token in (ink_token, bg_token):
                    self.assertIn(
                        token, palette,
                        f"the {name} palette has no {token}, so {what} is "
                        f"taking a colour from somewhere this cannot check.")
                ink, bg = palette[ink_token], palette[bg_token]
                ratio = self._contrast(ink, bg)
                self.assertGreaterEqual(
                    ratio, self.AA_NORMAL,
                    f"in {name}, {what} sets {ink.strip()} on {bg.strip()}, "
                    f"which is {ratio:.2f}:1. WCAG AA asks "
                    f"{self.AA_NORMAL}:1 for text this size.")

    def test_every_token_a_rule_asks_for_is_defined(self):
        """A var() naming nothing is silent.

        `.package .note` asked for --text-meta, which no palette ever
        defined, so the line took whatever colour it inherited instead of
        the muted grey it was written for. Nothing errors, nothing logs,
        and the page looks close enough to right that it stayed that way.
        """
        light, dark = self._palettes()
        used = set(re.findall(r"var\(\s*(--[\w-]+)", site.STYLESHEET))
        for name, palette in (("light", light), ("dark", dark)):
            missing = sorted(used - set(palette))
            self.assertEqual(
                missing, [],
                f"the {name} palette never defines {missing}, so every rule "
                f"asking for it silently falls back to an inherited value.")

    def test_no_colour_is_written_outside_the_palette(self):
        """Only the two :root blocks may name a colour.

        A literal in a rule does not move when the palette does, so it is
        correct in one mode and unreviewed in the other. Anything that
        needs a colour needs a token, including a shadow.
        """
        stripped = re.sub(r":root[^{]*\{[^{}]*\}", "", site.STYLESHEET, flags=re.S)
        stray = re.findall(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(", stripped)
        self.assertEqual(
            stray, [],
            f"{stray} is written into a rule rather than taken from a "
            f"token, so it stays put when the palette flips. Add a token "
            f"to both :root blocks and use it.")


class ReproducibleOutputTestCase(unittest.TestCase):
    """Two builds of the same approved bytes must produce the same files.

    CLAUDE.md calls this "the only reason the printed handouts and the app
    can be trusted to say the same thing", and it was not true. The DOCX
    and the PDF both embedded the wall clock, so the same approved lesson
    rendered twice produced two different files. The words matched and the
    bytes did not, which makes "rebuild it and compare" — the check the
    whole freeze line is supposed to enable — unable to answer.

    The renderers' own source was clean, so scanning it for `.now(` found
    nothing: the clock was read inside reportlab and python-docx. These
    tests look at the artefacts instead.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-repro-"))
        self.content, self.digest = build_lesson(self.tmp)
        self.lesson = load_lesson(SLUG, content_dir=self.content)
        self.piece = self.lesson.pieces[0]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_the_sheet_is_byte_identical_across_renders(self):
        a = sheet.render(self.lesson, self.piece, self.digest, self.tmp / "a.html")
        b = sheet.render(self.lesson, self.piece, self.digest, self.tmp / "b.html")
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_the_stylesheet_is_byte_identical_across_builds(self):
        """It is assembled from files on disk, so it must not vary either."""
        self.assertEqual(sheet.stylesheet(), sheet.stylesheet())

    def test_the_sheet_carries_no_build_time(self):
        """The lesson's date belongs on the sheet. Today's does not."""
        out = sheet.render(self.lesson, self.piece, self.digest, self.tmp / "c.html")
        text = out.read_text(encoding="utf-8")
        today = _dt.datetime.now(_dt.timezone.utc).date()
        self.assertNotEqual(today, self.lesson.date,
                            "pick a fixture Sunday that is not today")
        self.assertNotIn(today.isoformat(), text,
                         "the sheet embeds the build date, so a rebuild cannot "
                         "be compared against what was printed")

    def test_the_sheet_carries_the_source_hash(self):
        """Print, site and app export all say which bytes they came from."""
        out = sheet.render(self.lesson, self.piece, self.digest, self.tmp / "h.html")
        self.assertIn(self.digest, out.read_text(encoding="utf-8"))

    def test_the_weekly_package_is_byte_identical_across_builds(self):
        """The archive inherits whatever its contents do."""
        def build_package(tag: str) -> bytes:
            out = self.tmp / tag
            (out / "handouts").mkdir(parents=True, exist_ok=True)
            sheet.write_assets(out / "handouts", self.lesson)
            for piece in self.lesson.pieces:
                sheet.render(self.lesson, piece, self.digest,
                             out / "handouts" / sheet.filename(piece))
            handoff.write(self.lesson, out, self.digest)
            z = package.write(out, SLUG,
                              date_time=package.date_time_for(self.lesson.date))
            return z.read_bytes()

        self.assertEqual(build_package("p1"), build_package("p2"))

    def test_the_package_holds_the_handouts_and_the_handoff(self):
        out = self.tmp / "pkg"
        (out / "handouts").mkdir(parents=True, exist_ok=True)
        sheet.write_assets(out / "handouts", self.lesson)
        sheet.render(self.lesson, self.piece, self.digest,
                     out / "handouts" / "01-family-take-home.html")
        handoff.write(self.lesson, out, self.digest)
        z = package.write(out, SLUG)
        with zipfile.ZipFile(z) as zf:
            names = set(zf.namelist())
        self.assertIn("handouts/01-family-take-home.html", names)
        # The faces travel with the sheets, or a volunteer who unzips this
        # on a machine without them prints the week in Georgia.
        self.assertTrue(any(n.endswith(".woff2") for n in names))
        self.assertTrue(any(n.startswith("handoff/") for n in names))
        # Not a copy of the web site: this is what someone prints from.
        self.assertFalse(any(n.startswith("site/") for n in names))


class AppShellTestCase(unittest.TestCase):
    """The manifest, the icons and the service worker that make it installable."""

    def test_the_manifest_meets_the_android_install_criteria(self):
        m = json.loads(site.render_manifest())
        self.assertTrue(m.get("name") and m.get("short_name"))
        self.assertEqual(m["start_url"], "/")
        self.assertIn(m["display"], ("standalone", "fullscreen", "minimal-ui"))
        sizes = {i["sizes"] for i in m["icons"]}
        self.assertIn("192x192", sizes, "Android wants a 192px icon")
        self.assertIn("512x512", sizes, "Android wants a 512px icon")
        purposes = {i.get("purpose") for i in m["icons"]}
        self.assertIn("maskable", purposes,
                      "without a maskable icon Android crops the mark itself")

    def test_every_icon_the_manifest_names_is_committed(self):
        """A manifest naming an icon that does not exist fails the install."""
        public = ROOT / "services" / "site" / "public"
        for icon in json.loads(site.render_manifest())["icons"]:
            path = public / icon["src"].lstrip("/")
            self.assertTrue(path.is_file(),
                            f"{icon['src']} is in the manifest but not in the repo. "
                            f"Run tools/make_icons.py.")

    def test_the_service_worker_is_versioned_by_content_not_by_a_clock(self):
        a = site.render_service_worker("deadbeef", ["/"])
        b = site.render_service_worker("deadbeef", ["/"])
        self.assertEqual(a, b)
        self.assertIn('"stpaul-deadbeef"', a)
        self.assertNotEqual(a, site.render_service_worker("cafe", ["/"]))

    def test_the_service_worker_never_caches_handouts(self):
        """A year of PDFs would fill a phone."""
        sw = site.render_service_worker("v", ["/"])
        self.assertIn("pdf|docx|zip", sw)

    def test_every_page_links_the_manifest_and_the_icons(self):
        tmp = Path(tempfile.mkdtemp(prefix="stpaul-shell-"))
        try:
            content, digest = build_lesson(tmp)
            lesson = load_lesson(SLUG, content_dir=content)
            for path in site.write(lesson, tmp / "dist", digest):
                if path.suffix != ".html":
                    continue
                html = path.read_text(encoding="utf-8")
                self.assertIn('rel="manifest"', html)
                self.assertIn('name="theme-color"', html)
                self.assertIn('rel="apple-touch-icon"', html)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class WorkerKeyTestCase(unittest.TestCase):
    """The Worker maps a URL path onto an R2 key, and nothing else.

    Run against the real file rather than a copy of the logic, because a
    copy is how two things that must agree stop agreeing.
    """

    def setUp(self):
        if not WORKER.is_file():
            self.skipTest("services/site/worker.js not in this checkout")
        if shutil.which("node") is None:
            self.skipTest("node is not available")

    def key_for(self, paths: list[str]) -> list[str | None]:
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        const src = readFileSync({json.dumps(str(WORKER))}, 'utf8');
        const mod = await import(
          'data:text/javascript;base64,' +
          Buffer.from(src + '\\nexport {{ keyFor }};').toString('base64'));
        const out = {json.dumps(paths)}.map((p) => mod.keyFor(p));
        process.stdout.write(JSON.stringify(out));
        """
        res = subprocess.run([sys.executable and "node", "--input-type=module",
                              "-e", script],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(
                "could not evaluate keyFor out of worker.js. It must stay a "
                f"top-level `function keyFor`.\n{res.stderr}")
        return json.loads(res.stdout)

    def test_paths_map_onto_the_keys_publish_site_writes(self):
        got = self.key_for([
            "/", "/index.html",
            "/2026-01-04-test", "/2026-01-04-test/",
            "/2026-01-04-test/pieces/01-family-take-home.html",
            "/assets/site.css",
            "/handouts/2026-01-04-test/01-family-take-home.pdf",
        ])
        self.assertEqual(got, [
            "index.html", "index.html",
            "2026-01-04-test/index.html", "2026-01-04-test/index.html",
            "2026-01-04-test/pieces/01-family-take-home.html",
            "assets/site.css",
            "handouts/2026-01-04-test/01-family-take-home.pdf",
        ])

    def test_nothing_climbs_out_of_the_bucket(self):
        got = self.key_for([
            "/../secret", "/a/../../secret", "/%2e%2e/secret",
            "/%2E%2E%2Fsecret", "/a/./../../b",
        ])
        self.assertTrue(all(k is None for k in got),
                        f"a traversal produced a key: {got}")


class WorkerRangeTestCase(unittest.TestCase):
    """A recording is served in parts, and is the only thing that is."""

    def setUp(self):
        if shutil.which("node") is None:
            self.skipTest("node is not available")

    def ask(self, *requests):
        """Run the real Worker over a ten-byte object in a stand-in bucket."""
        script = f"""
        import {{ readFileSync }} from 'node:fs';
        const src = readFileSync({json.dumps(str(WORKER))}, 'utf8');
        const mod = await import('data:text/javascript;base64,' +
          Buffer.from(src).toString('base64'));
        const bytes = '0123456789';
        const has = (k) => ['s/podcast.m4a', 's/a.pdf'].includes(k);
        const meta = {{ size: 10, httpEtag: '"v2"',
          writeHttpMetadata: (h) => h.set('Content-Type', 'audio/mp4') }};
        const SITE = {{
          head: async (k) => has(k) ? meta : null,
          get: async (k, o = {{}}) => !has(k) ? null : {{ ...meta, body: o.range
            ? bytes.slice(o.range.offset, o.range.offset + o.range.length) : bytes }},
        }};
        const out = [];
        for (const [path, method, headers] of {json.dumps(requests)}) {{
          const r = await mod.default.fetch(
            new Request('https://x.test' + path, {{ method, headers }}), {{ SITE }});
          out.push([r.status, await r.text(), r.headers.get('Content-Range'),
                    r.headers.get('Accept-Ranges'), r.headers.get('Content-Security-Policy')]);
        }}
        process.stdout.write(JSON.stringify(out));
        """
        res = subprocess.run(["node", "--input-type=module", "-e", script],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def ranges(self, *values, path="/s/podcast.m4a", method="GET", **extra):
        return [r[:3] for r in self.ask(*([path, method, {"Range": v, **extra}] for v in values))]

    def test_a_phone_gets_the_part_it_asked_for(self):
        self.assertEqual(self.ranges("bytes=0-1", "bytes=4-", "bytes=-3", "bytes=8-99"), [
            [206, "01", "bytes 0-1/10"],
            [206, "456789", "bytes 4-9/10"],
            [206, "789", "bytes 7-9/10"],
            [206, "89", "bytes 8-9/10"],
        ])

    def test_a_range_past_the_end_is_refused_and_says_the_size(self):
        self.assertEqual(self.ranges("bytes=10-", "bytes=-0"),
                         [[416, "", "bytes */10"]] * 2)

    def test_a_range_it_cannot_read_gets_the_whole_recording(self):
        self.assertEqual(self.ranges("bytes=0-1,4-5", "bytes=5-2", "bytes=-", "lines=1-2"),
                         [[200, "0123456789", None]] * 4)

    def test_a_replaced_recording_is_never_joined_to_the_old_one(self):
        self.assertEqual(self.ranges("bytes=4-", **{"If-Range": '"v1"'}),
                         [[200, "0123456789", None]])
        self.assertEqual(self.ranges("bytes=4-", **{"If-Range": '"v2"'}),
                         [[206, "456789", "bytes 4-9/10"]])

    def test_nothing_else_is_served_in_parts(self):
        self.assertEqual(self.ranges("bytes=0-1", path="/s/a.pdf"), [[200, "0123456789", None]])
        self.assertEqual(self.ranges("bytes=0-1", method="HEAD"), [[200, "", None]])
        self.assertEqual(self.ranges("bytes=0-1", path="/none/podcast.m4a")[0][0], 404)

    def test_the_page_may_play_a_recording_from_here_and_only_here(self):
        [whole] = self.ask(["/s/podcast.m4a", "GET", {}])
        self.assertEqual(whole[3], "bytes")
        self.assertIn("media-src 'self';", whole[4])


class PodcastTestCase(unittest.TestCase):
    """The recording is offered when there is one, and never otherwise."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-podcast-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.content, self.digest = build_lesson(self.tmp)
        self.lesson = load_lesson(SLUG, content_dir=self.content)
        self.recording = self.tmp / f"{SLUG}.m4a"

    def write(self):
        site.write(self.lesson, self.tmp / "dist", self.digest, recording=self.recording)
        d = self.tmp / "dist" / "site"
        return d, (d / "index.html").read_text(encoding="utf-8")

    def test_the_lesson_page_plays_the_recording_that_travels_with_it(self):
        self.recording.write_bytes(b"invented sound")
        d, html = self.write()
        self.assertEqual((d / "podcast.m4a").read_bytes(), b"invented sound")
        self.assertIn(f'src="/{SLUG}/podcast.m4a"', html)
        self.assertIn("<audio controls", html)
        self.assertNotIn("autoplay", html)
        self.assertIn('href="#podcast"', html)
        self.assertIn('id="podcast"', html)
        self.assertLess(html.index("What They Heard"), html.index('id="podcast"'),
                        "the page opens on the Family Take-Home")

    def test_a_sunday_without_one_offers_nothing(self):
        self.recording.write_bytes(b"invented sound")
        self.write()
        self.recording.unlink()
        d, html = self.write()
        self.assertFalse((d / "podcast.m4a").exists())
        self.assertNotIn("<audio", html)
        self.assertNotIn("#podcast", html)

    def test_a_phone_does_not_keep_every_recording(self):
        self.assertIn("zip|m4a", site.render_service_worker("v", ["/"]))


class PublishGateTestCase(unittest.TestCase):
    """Publishing re-asks the two questions the build already asked.

    A BUILD-PROVENANCE.json is a record of what was true when the build
    ran, and publishing can happen much later. These are the cases where
    trusting that record would put the wrong words in front of the
    congregation.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-publish-"))
        self.content, self.digest = build_lesson(self.tmp)
        self.approvals = self.tmp / "approvals"
        self.approvals.mkdir()
        self.dist = self.tmp / "dist"

        import publish_site
        self.publish_site = publish_site

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- when the week turns -------------------------------------------

    def test_the_week_turns_at_midnight_after_sunday(self):
        """Saturday morning already shows the coming Sunday, and the page
        turns to the Sunday after when Sunday ends. Tested at the minute
        either side rather than somewhere safely in the middle.

        week_date takes a time already in the church's timezone, so this
        runs on a machine with no IANA database. Only as_of_date needs
        one, and that is the runner.
        """
        entries = [{"slug": "2026-09-27-c", "date": "2026-09-27"},
                   {"slug": "2026-10-04-d", "date": "2026-10-04"}]
        current = lambda now: site.arrange(
            entries, self.publish_site.week_date(now))[0]["slug"]

        self.assertEqual(current(_dt.datetime(2026, 9, 26, 10, 38)),   # Saturday
                         "2026-09-27-c", "Saturday did not show the coming Sunday")
        self.assertEqual(current(_dt.datetime(2026, 9, 27, 23, 59)),
                         "2026-09-27-c", "the week turned early")
        self.assertEqual(current(_dt.datetime(2026, 9, 28, 0, 0)),
                         "2026-10-04-d", "the week did not turn at midnight")

    def test_sunday_night_does_not_start_the_next_week(self):
        """The lesson taught that morning is still the one up on Sunday
        evening, when a family sits down with the take-home.
        """
        late = _dt.datetime(2026, 9, 27, 23, 0)          # the Sunday, late
        current, _, _ = site.arrange(
            [{"slug": "2026-09-27-c", "date": "2026-09-27"},
             {"slug": "2026-10-04-d", "date": "2026-10-04"}],
            self.publish_site.week_date(late))
        self.assertEqual(current["slug"], "2026-09-27-c",
                         "a late Sunday started the next week early")

    def build(self, *, approved=True, draft=False, source=None):
        out = self.dist / SLUG
        (out / "handouts").mkdir(parents=True, exist_ok=True)
        lesson = load_lesson(SLUG, content_dir=self.content)
        site.write(lesson, out, source or self.digest, draft=draft)
        (out / "BUILD-PROVENANCE.json").write_text(json.dumps({
            "sunday": SLUG,
            "source_sha256": source or self.digest,
            "approved": approved,
            "approval_status": "ok" if approved else "unapproved",
            "draft": draft,
        }), encoding="utf-8")

    def approve(self):
        review = approval.Review.new(reviewer="Bryan Wolfmueller", role="pastor",
                                     decision=approval.APPROVED,
                                     content_sha256=self.digest)
        approval.record_review(SLUG, review, content_dir=self.content,
                               approvals_dir=self.approvals,
                               standards_dir=FIXTURE_STANDARDS)

    def candidate(self):
        return self.publish_site.candidate(
            SLUG, self.dist, content_dir=self.content,
            approvals_dir=self.approvals, standards_dir=FIXTURE_STANDARDS)

    def test_an_approved_current_build_publishes(self):
        self.build()
        self.approve()
        self.assertEqual(self.candidate()["slug"], SLUG)

    def test_staging_copies_print_assets_and_records_their_types(self):
        from unittest.mock import patch
        self.build()
        self.approve()
        (self.dist / SLUG / 'site' / 'podcast.m4a').write_bytes(b'invented sound')
        assets = self.dist / SLUG / 'handouts' / '_print' / 'assets' / 'fonts'
        assets.mkdir(parents=True)
        (assets / 'test.woff2').write_bytes(b'invented font bytes')
        out = self.tmp / 'staged'
        with patch.object(self.publish_site, 'as_of_date', return_value=_dt.date(2026, 1, 4)):
            rows = self.publish_site.stage([self.candidate()], out)
        key = f'handouts/{SLUG}/_print/assets/fonts/test.woff2'
        self.assertEqual((out / key).read_bytes(), b'invented font bytes')
        types = {r['key']: r['content_type'] for r in rows}
        self.assertEqual(types[key], 'font/woff2')
        self.assertEqual(types[f'{SLUG}/podcast.m4a'], 'audio/mp4')
        self.assertNotIn('podcast.m4a', (out / 'sw.js').read_text(encoding='utf-8'))

    def test_malformed_build_record_is_an_error_not_an_empty_site(self):
        from unittest.mock import patch
        self.build()
        (self.dist / SLUG / 'BUILD-PROVENANCE.json').write_text('{broken', encoding='utf-8')
        with patch.object(sys, 'argv', ['publish_site.py', '--local', '--dist', str(self.dist)]):
            self.assertEqual(self.publish_site.main(), 1)

    def test_no_builds_has_a_distinct_exit_status(self):
        from unittest.mock import patch
        with patch.object(sys, 'argv', ['publish_site.py', '--local', '--dist', str(self.dist)]):
            self.assertEqual(self.publish_site.main(), self.publish_site.NOTHING_TO_PUBLISH)

    def test_a_draft_is_never_published(self):
        self.build(draft=True)
        self.approve()
        with self.assertRaises(self.publish_site.Skipped) as e:
            self.candidate()
        self.assertIn("draft", str(e.exception))

    def test_an_unapproved_build_is_never_published(self):
        self.build(approved=False)
        with self.assertRaises(self.publish_site.Skipped):
            self.candidate()

    def test_a_stale_build_is_never_published(self):
        """Content moved after the build. The fix is to rebuild."""
        self.build()
        self.approve()
        (self.content / SLUG / "pieces" / "01-family-take-home.md").write_text(
            PIECE.replace("A retelling", "A different retelling"), encoding="utf-8")
        with self.assertRaises(self.publish_site.Skipped) as e:
            self.candidate()
        self.assertIn("changed", str(e.exception))

    def test_a_build_whose_approval_was_withdrawn_is_not_published(self):
        """The provenance still says approved. The approvals directory does not."""
        self.build()
        with self.assertRaises(self.publish_site.Skipped) as e:
            self.candidate()
        self.assertIn("approval", str(e.exception).lower())


OVERVIEW = {
    "kind": "overview", "title": "Invented Overview", "subtitle": "A year",
    "units": [{"title": "Unit 1 <b>", "sundays": [
        {"date": "2026-01-04", "date_display": "January 4, 2026", "day": "Listed name",
         "gospel": "Luke 1:1-4", "theme": "Listed theme"},
        {"date": "2026-01-11", "date_display": "January 11, 2026", "day": "Not yet",
         "gospel": "Luke 1:5-7", "note": "No class"}]}]}
LEVELS = {
    "kind": "levels", "title": "Invented Levels", "notices": ["An invented notice."],
    "levels": [{"level": 1, "contents": "Something short", "reward": "A star",
                "body": "### A part\n\n**A question?**\nAn <i>answer</i>."}]}


class PageTestCase(unittest.TestCase):
    """The pages that belong to no one Sunday, and the gate they pass."""

    def setUp(self):
        import publish_site
        self.publish_site = publish_site
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-pages-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dirs = dict(pages_dir=self.tmp / "pages", approvals_dir=self.tmp / "approvals",
                         standards_dir=FIXTURE_STANDARDS)
        for slug, page in (("a-levels", LEVELS), ("b-overview", OVERVIEW)):
            (self.tmp / "pages" / slug).mkdir(parents=True)
            (self.tmp / "pages" / slug / "page.yml").write_text(json.dumps(page), encoding="utf-8")

    def approve(self, slug):
        digest, _ = hashing.content_hash(self.tmp / "pages" / slug)
        approval.record_review(
            slug, approval.Review.new(reviewer="Bryan Wolfmueller", role="pastor",
                                      decision=approval.APPROVED, content_sha256=digest),
            content_dir=self.dirs["pages_dir"], approvals_dir=self.dirs["approvals_dir"],
            standards_dir=FIXTURE_STANDARDS)

    def test_only_an_approved_page_publishes_and_an_edit_withdraws_it(self):
        ready, waiting = self.publish_site.approved_pages(**self.dirs)
        self.assertEqual((ready, len(waiting)), ([], 2))
        self.approve("a-levels")
        self.approve("b-overview")
        ready, waiting = self.publish_site.approved_pages(**self.dirs)
        self.assertEqual([p["slug"] for p in ready], ["a-levels", "b-overview"])
        f = self.tmp / "pages" / "a-levels" / "page.yml"
        f.write_text(f.read_text(encoding="utf-8").replace("short", "long"), encoding="utf-8")
        ready, waiting = self.publish_site.approved_pages(**self.dirs)
        self.assertEqual([p["slug"] for p in ready], ["b-overview"])
        self.assertEqual(waiting[0][0], "a-levels")

    def test_staging_writes_the_pages_and_the_reference_shelf_links_them(self):
        from unittest.mock import patch
        self.approve("a-levels")
        pages, _ = self.publish_site.approved_pages(**self.dirs)
        out = self.tmp / "staged"
        with patch.object(self.publish_site, "as_of_date", return_value=_dt.date(2026, 1, 4)):
            self.publish_site.stage([], out, pages)
        self.assertIn("An invented notice.", (out / "a-levels" / "index.html").read_text(encoding="utf-8"))
        self.assertIn('href="/a-levels/"',
                      (out / "reference" / "index.html").read_text(encoding="utf-8"))
        self.assertIn('"/a-levels/"', (out / "sw.js").read_text(encoding="utf-8"))

    def test_the_overview_links_only_what_is_published(self):
        entry = {"slug": SLUG, "date": "2026-01-04", "liturgical_day": "Lesson name",
                 "gospel": "Luke 1:1-4", "theme": "Lesson theme"}
        html = site.render_page(OVERVIEW, "f" * 64, published=[entry])
        self.assertIn(f'href="/{SLUG}/"><span class="top"><span class="date">Sun, Jan 4, 2026<', html)
        self.assertIn('<span class="day">Lesson name</span>', html)
        self.assertIn("Lesson theme", html)
        self.assertNotIn("Listed", html)
        self.assertIn('<span class="day">Not yet</span>', html)
        self.assertIn("No class", html)
        self.assertIn("Unit 1 &lt;b&gt;", html)

    def test_levels_open_without_script_and_escape_their_text(self):
        html = site.render_page(LEVELS, "f" * 64)
        self.assertIn("<details", html)
        self.assertIn("Reward: A star", html)
        self.assertIn("<strong>A question?</strong><br>An &lt;i&gt;answer", html)
        self.assertEqual(html.count("<script"), 1)
        self.assertIn("f" * 64, html)


class PictureTestCase(unittest.TestCase):
    """A picture on paper is a picture on the site, from the same file."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-picture-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.content, self.digest = build_lesson(self.tmp)
        d = self.content / SLUG
        (d / "pieces" / "14-teaching-picture.md").write_text(
            PIECE.replace("family-take-home", "teaching-picture")
            .replace("family_take_home", "teaching_picture").replace("order: 1", "order: 14"),
            encoding="utf-8")
        with (d / "lesson.yml").open("a", encoding="utf-8") as f:
            f.write('art:\n  source: "art/plate.webp"\n  plate_title: "Invented <Plate>"\n'
                    'craft_art:\n  source: "art/craft.svg"\n  piece: prek-teacher-guide\n')

    def pages(self):
        lesson = load_lesson(SLUG, content_dir=self.content)
        return (site.render_sunday(lesson, self.digest),
                {p.id: site.render_piece(lesson, p, self.digest) for p in lesson.pieces}, lesson)

    def test_each_picture_is_shown_from_the_file_the_build_writes(self):
        art = self.content / SLUG / "art"
        art.mkdir()
        (art / "plate.webp").write_bytes(b"invented")
        (art / "craft.svg").write_bytes(b"<svg/>")
        sunday, pieces, lesson = self.pages()
        plate = f"/handouts/{SLUG}/{sheet.ASSET_DIR}/art/plate.webp"
        self.assertIn(f'src="{plate}" alt="Invented &lt;Plate&gt;"', sunday)
        self.assertIn('<a href="/%s/pieces/14-teaching-picture.html"><img' % SLUG, sunday)
        self.assertIn(f'<a href="{plate}"><img src="{plate}"', pieces["teaching-picture"])
        self.assertIn("art/craft.svg", pieces["prek-teacher-guide"])
        self.assertNotIn("/art/", pieces["family-take-home"])
        written = sheet.write_assets(self.tmp / "handouts", lesson)
        self.assertTrue(any(w.as_posix().endswith(f"{sheet.ASSET_DIR}/art/plate.webp") for w in written))

    def test_a_picture_not_on_file_leaves_no_broken_image(self):
        sunday, pieces, _ = self.pages()
        for html in (sunday, *pieces.values()):
            self.assertNotIn("<figure", html)


if __name__ == "__main__":
    unittest.main()


class DispatchTestCase(unittest.TestCase):
    """The approval Worker's dispatch, run as the real file.

    This is how an approval reaches the congregation and how the week
    turns over after Sunday, so the two things that matter are that
    it never throws, and that it never fails quietly. `fetch` resolves
    normally on a 403, so a token with the wrong scope once looked
    exactly like success.
    """

    def setUp(self):
        if not APPROVAL_WORKER.is_file():
            self.skipTest("services/approval/worker.js not in this checkout")
        if shutil.which("node") is None:
            self.skipTest("node is not available")
        self.tmp = Path(tempfile.mkdtemp(prefix="stpaul-dispatch-"))

    def tearDown(self):
        shutil.rmtree(getattr(self, "tmp", None) or ".", ignore_errors=True)

    def module(self) -> Path:
        """The real worker, with one line stubbed, as an importable file.

        wrangler bundles the review app as text through a [[rules]]
        entry. node cannot resolve that import and it has nothing to do
        with dispatching, so stub exactly that line and leave every other
        line of the real file alone. If the import ever moves, the count
        below fails rather than the stub silently doing nothing.
        """
        src = APPROVAL_WORKER.read_text(encoding="utf-8")
        stubbed, n = re.subn(
            r"""^import\s+(\w+)\s+from\s+["'][^"']+\.html["'];?$""",
            r'const \1 = "";', src, flags=re.M)
        self.assertEqual(n, 1,
                         "the review app import moved; this stub is stale")

        out = self.tmp / "worker.mjs"
        out.write_text(stubbed + "export { dispatch };\n",
                       encoding="utf-8")
        return out

    def run_worker(self) -> dict:
        script = """
        const mod = await import(%s);

        const logs = [];
        const cap = (lvl) => (...a) => logs.push(lvl + ': ' + a.join(' '));
        console.log = cap('log');
        console.warn = cap('warn');
        console.error = cap('error');

        const env = { PUBLISH_REPO: 'o/r', PUBLISH_DISPATCH_TOKEN: 'tok' };
        const out = {};
        const call = (e, t, p) => mod.dispatch(e, t, p)
          .then(() => 'returned', (err) => 'THREW: ' + err.message);

        globalThis.fetch = async () => new Response('nope', { status: 403 });
        out.refused = await call(env, 'approval-recorded', {});

        globalThis.fetch = async () => new Response(null, { status: 204 });
        out.accepted = await call(env, 'approval-recorded', {});

        out.unset = await call({}, 'content-changed', {});

        globalThis.fetch = async () => { throw new Error('network down'); };
        out.threw = await call(env, 'content-changed', {});

        out.hasScheduled = typeof mod.default.scheduled === 'function';
        out.logs = logs;
        process.stdout.write(JSON.stringify(out));
        """ % json.dumps(self.module().as_uri())

        res = subprocess.run(["node", "--input-type=module", "-e", script],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(
                "could not evaluate dispatch out of the approval worker. It "
                "must stay a top-level `function dispatch`.\n" + res.stderr)
        return json.loads(res.stdout)

    def test_a_dispatch_never_fails_an_approval(self):
        """The decision is already committed by the time this runs. A
        notification that fails must never look like an approval that
        failed."""
        out = self.run_worker()
        for case in ("refused", "accepted", "unset", "threw"):
            self.assertEqual(out[case], "returned",
                             f"dispatch threw on the {case} path")

    def test_a_refusal_is_reported_rather_than_swallowed(self):
        """fetch resolves on a 403. Without a status check, a token with
        the wrong scope is silence, and silence is what a working publish
        also sounds like."""
        logs = self.run_worker()["logs"]
        refused = [l for l in logs if l.startswith("error:") and "403" in l]
        self.assertTrue(refused, f"no error logged for a 403; got {logs}")
        self.assertIn("PUBLISH_DISPATCH_TOKEN", refused[0],
                      "the error does not say what to go and look at")

    def test_an_unconfigured_worker_says_so(self):
        logs = self.run_worker()["logs"]
        self.assertTrue([l for l in logs if l.startswith("warn:")
                         and "PUBLISH_REPO" in l],
                        f"nothing warned that the dispatch is unset; got {logs}")

    def test_the_worker_has_a_scheduled_handler(self):
        """Nothing dispatches at midnight after Sunday except a schedule:
        no approval happens then, and the front page still has to turn."""
        self.assertTrue(self.run_worker()["hasScheduled"],
                        "no scheduled() export, so the week never turns")
