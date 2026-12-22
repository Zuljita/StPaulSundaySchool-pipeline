"""What each kind of paragraph becomes on the sheet.

All wording here is invented. No Scripture, no hymn, no curriculum.
"""

import datetime as dt
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stpaul.render import sheet  # noqa: E402


class WhatAParagraphIs(unittest.TestCase):
    def test_a_prayer_is_set_in_the_tint_panel(self):
        html = sheet._set("**The Opening Prayer.** An invented prayer. Amen.")
        self.assertIn('class="tint"', html)
        self.assertIn("An invented prayer. Amen.", html)

    def test_a_verse_with_its_reference_is_set_as_a_verse(self):
        html = sheet._set("An invented line to learn by heart (1 John 1:9 ESV)")
        self.assertIn('class="verse"', html)
        self.assertIn('<p class="ref">1 John 1:9 ESV</p>', html)

    def test_a_parenthesis_that_is_no_reference_stays_prose(self):
        html = sheet._set("An invented remark with an aside (said quietly)")
        self.assertNotIn('class="verse"', html)

    def test_a_question_stands_over_its_answer(self):
        html = sheet._set("**“An invented question?”** An invented answer.")
        self.assertIn('class="qa"', html)
        self.assertLess(html.index("question"), html.index("answer"))

    def test_a_stanza_keeps_its_lines_and_its_number(self):
        html = sheet._set("2 Line one,\nLine two,\nLine three,\nLine four.")
        self.assertIn('<span class="n">2</span>', html)
        self.assertEqual(html.count("<span>Line"), 4)

    def test_a_wholly_bold_paragraph_is_a_prompt(self):
        self.assertIn('class="lead"', sheet._set("**What is invented here?**"))

    def test_choices_to_circle_stand_apart(self):
        html = sheet._set("Circle one: THIS ONE   THAT ONE")
        self.assertIn('THIS ONE <span class="choice">THAT ONE</span>', html)

    def test_an_ordinary_paragraph_is_left_a_paragraph(self):
        self.assertEqual(sheet._set("Invented words."), "<p>Invented words.</p>")


class VerseNumbers(unittest.TestCase):
    def test_bare_numbers_in_the_range_are_marked(self):
        self.assertEqual(
            sheet._number_verses("4 First words. 5 More words.", "Fakebook 1:4-5"),
            "[4]First words. [5]More words.")

    def test_a_number_in_the_prose_is_not_a_verse(self):
        text = "4 There were 12 baskets. 5 More words."
        self.assertIn("were 12 baskets", sheet._number_verses(text, "Fakebook 1:4-5"))

    def test_the_text_is_untouched_unless_every_verse_is_found(self):
        text = "4 First words. More words with no mark."
        self.assertEqual(sheet._number_verses(text, "Fakebook 1:4-5"), text)


class TheSeason(unittest.TestCase):
    def lesson(self, day, name):
        return types.SimpleNamespace(
            date=day, meta={"date": str(day), "sunday": name, "occasion": name},
            sunday=name)

    def test_a_saints_day_within_christmas_is_marked_christmas(self):
        season, var = sheet._season(self.lesson(dt.date(2026, 12, 27), "An Invented Saint"))
        self.assertEqual((season, var), sheet.SEASONS["christmas"])

    def test_a_saints_day_outside_it_claims_no_season(self):
        self.assertEqual(sheet._season(self.lesson(dt.date(2026, 10, 18), "An Invented Saint")),
                         ("", None))


if __name__ == "__main__":
    unittest.main()
