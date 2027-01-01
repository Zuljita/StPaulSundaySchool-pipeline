"""The build reads its own sheets back and refuses changed words.

Invented text throughout: this repository holds no curriculum.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from stpaul.model import load_lesson  # noqa: E402
from stpaul.render import fidelity, sheet, site  # noqa: E402
from stpaul.render.blocks import blocks, lines  # noqa: E402
import test_sheet as base  # noqa: E402

FAMILY = """\
---
piece: family-take-home
type: family_take_home
level: all
order: 1
---

# A title the pastor approved

**A theme line, identical on every piece.**

Family Take-Home · January 4, 2026 · Trinity 99 · Fakebook 1:1-4

An invented opening paragraph for the whole household.

## What They Heard

An invented account of seven words.
"""

HANDOUT = """\
---
piece: primary-student-handout
type: student_handout
level: primary
order: 6
---

# A title the pastor approved

## Hymn

First invented line
Second invented line

## The Text

1 Placeholder words one.

2 Placeholder words two. (ESV)

## Finish It

He said, “I am not the ________.”

________________________________________

| Left | Right |
|---|---|
| An invented cell | |

## Closing

An invented blessing.
"""

CRAFT = """\
---
piece: prek-craft-page
type: craft_page
level: pre_k
order: 5
---

# A title the pastor approved

## The Craft

1. Color the invented star.
2. Cut along the line.
"""

PICTURE = """\
---
piece: teaching-picture
type: teaching_picture
level: all
order: 14
---

# A title the pastor approved

## About the Picture

An invented note about an invented picture.
"""

LESSON = (base.FILLED_LESSON
          .replace("date: 2026-01-04", "date: 2026-10-04")
          .replace("art:\n  source: null", "art:\n  source: art/plate.webp\n  credit: An Invented Artist")
          + "craft_art:\n  source: art/color.svg\n  piece: prek-craft-page\n")


class Fidelity(base.SheetTestCase):
    lesson_yml = LESSON

    def setUp(self):
        super().setUp()
        root = self.lesson.dir
        for name, text in (("01-family-take-home.md", FAMILY),
                           ("06-primary-student-handout.md", HANDOUT),
                           ("05-prek-craft-page.md", CRAFT),
                           ("14-teaching-picture.md", PICTURE)):
            (root / "pieces" / name).write_text(text, encoding="utf-8")
        (root / "art").mkdir()
        (root / "art" / "plate.webp").write_bytes(b"x")
        (root / "art" / "color.svg").write_text("<svg/>", encoding="utf-8")
        self.lesson = load_lesson(base.SLUG, content_dir=root.parent)

    def piece(self, kind):
        return next(p for p in self.lesson.pieces if p.type == kind)

    def faults(self, kind, change=lambda h: h):
        html = change(self.render(kind))
        return fidelity.compare(fidelity.page_words(html), self.lesson, self.piece(kind))

    def test_every_sheet_and_site_page_carries_its_piece(self):
        for p in self.lesson.pieces:
            with self.subTest(piece=p.id):
                self.assertEqual(self.faults(p.type), [])
                page = site.render_piece(self.lesson, p, "a" * 64)
                self.assertEqual(
                    fidelity.compare(fidelity.page_words(page), self.lesson, p), [])

    def test_a_map_prints_only_the_labels_the_lesson_declares(self):
        root = self.lesson.dir
        (root / "art" / "map.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg"><text>Bethlehem</text></svg>',
            encoding="utf-8")
        page = root / "pieces" / "05-prek-craft-page.md"
        page.write_text(CRAFT.rstrip() + "\n\n## The Map\n\nTrace the invented road.\n",
                        encoding="utf-8")
        declared = LESSON + "map:\n  source: art/map.svg\n  labels: [%s]\n"
        for labels, clean in (("Bethlehem", True), ("Egypt", False)):
            (root / "lesson.yml").write_text(declared % labels, encoding="utf-8")
            self.lesson = load_lesson(base.SLUG, content_dir=root.parent)
            with self.subTest(labels=labels):
                self.assertIn("<text>Bethlehem</text>", self.render("craft_page"))
                self.assertEqual(self.faults("craft_page") == [], clean)

    def test_a_dropped_changed_added_or_moved_word_is_caught(self):
        for name, old, new in (
                ("dropped", "invented account", "account"),
                ("changed", "invented account", "imagined account"),
                ("added", "of seven words.", "of seven words, plainly told."),
                ("moved", "invented account", "account invented")):
            with self.subTest(name):
                def change(h, old=old, new=new):
                    self.assertIn(old, h)
                    return h.replace(old, new)
                self.assertTrue(self.faults("family_take_home", change))

    def test_a_changed_number_is_caught(self):
        self.assertTrue(self.faults("student_handout",
                                    lambda h: h.replace("Second invented", "2 invented")))

    def test_a_missing_paragraph_is_caught(self):
        faults = self.faults("family_take_home", lambda h: re.sub(
            r"<p>An invented opening paragraph.*?</p>", "", h))
        self.assertTrue(any("the opening" in f for f in faults), faults)

    # What the check was written for: each of these printed wrong.

    def test_the_family_opening_prints(self):
        self.assertIn("An invented opening paragraph", self.render("family_take_home"))

    def test_the_gospel_prints_once_on_a_handout(self):
        self.assertEqual(base.text_of(self.render("student_handout"))
                         .count("Placeholder words one"), 1)

    def test_lines_blanks_tables_and_writing_rules_survive(self):
        html = self.render("student_handout")
        self.assertIn("First invented line<br>Second invented line", html)
        self.assertRegex(html, r'not the <span class="blank"[^>]*></span>\.')
        self.assertIn('<div class="lines"><span></span></div>', html)
        self.assertIn("<td>An invented cell</td>", html)
        self.assertNotIn("|---", html)

    def test_wrapped_prose_still_flows(self):
        self.assertEqual(lines("One sentence that\nwas wrapped."),
                         ["One sentence that was wrapped."])
        self.assertEqual([k for k, _ in blocks("---")], ["rule"])

    def test_the_craft_page_has_its_coloring_sheet_and_no_gospel(self):
        html = self.render("craft_page")
        self.assertNotIn("Placeholder words", html)
        self.assertIn("_assets/art/color.svg", html)

    def test_the_teaching_picture_front_is_only_the_picture(self):
        pages = self.render("teaching_picture").split('<section class="page')[1:]
        self.assertEqual(len(pages), 2)
        self.assertEqual(base.text_of('<section class="page' + pages[0]).strip(), "")
        self.assertIn("_assets/art/plate.webp", pages[0])
        self.assertIn("An invented note", pages[1])

    def test_no_file_name_is_printed_as_a_credit(self):
        self.assertNotIn("art/plate.webp", base.text_of(self.render("student_handout")))
        self.assertIn("An Invented Artist", self.render("student_handout"))


del base.SheetTestCase  # imported for its fixture, not to run again

if __name__ == "__main__":
    unittest.main()
