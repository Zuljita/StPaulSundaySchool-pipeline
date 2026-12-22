"""An approval given in a session: whose, of what, and in which words."""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import approve  # noqa: E402

SLUG = "2026-01-04-advent-99"
META = {"date": "2026-01-04", "liturgical_day": "Ninety-ninth Sunday in Advent"}
DIGEST = "ab12" * 16
PASTOR = {"name": "A Pastor", "role": "pastor"}


class InSession(unittest.TestCase):
    def run_main(self, *extra, entry=PASTOR, errors=0):
        """main() off a runner, with invented content and a captured record."""
        recorded = []
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["approve.py", SLUG, "--reviewer",
                                                entry["name"], *extra]), \
                mock.patch.object(approve, "CONTENT_DIR", Path(tmp)), \
                mock.patch.object(approve, "content_hash", lambda d: (DIGEST, {})), \
                mock.patch.object(approve, "load_lesson", lambda s: mock.Mock(meta=META)), \
                mock.patch.object(approve, "load_rules", lambda: {}), \
                mock.patch.object(approve, "check_lesson", lambda *a: []), \
                mock.patch.object(approve, "summarize", lambda f: (errors, 0)), \
                mock.patch.object(approve, "reviewer_roster", lambda: {"reviewers": [entry]}), \
                mock.patch.object(approve, "record_review", lambda s, r, **k: recorded.append(r)), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            (Path(tmp) / SLUG).mkdir()
            code = approve.main()
        return code, recorded

    def test_plain_words_naming_the_sunday_are_recorded_as_said(self):
        for words in ("I approve Advent 99.", "January 4 is approved",
                      "Approved: Ninety-ninth Sunday in Advent"):
            with self.subTest(words):
                code, got = self.run_main("--words", words, "--shown", DIGEST[:12])
                self.assertEqual(code, 0)
                self.assertEqual((got[0].method, got[0].note, got[0].content_sha256),
                                 ("in-session", words, DIGEST))
                self.assertEqual(got[0].verified_identity, "")

    def test_anything_short_of_that_is_not_an_approval(self):
        for words in ("Looks good", "I approve it", "Advent 99 looks great",
                      "I approve Advent 9", "I do not approve Advent 99",
                      "I’ll approve Advent 99 once the hymn is fixed",
                      "I approve Advent 99 except the craft page"):
            with self.subTest(words):
                code, got = self.run_main("--words", words, "--shown", DIGEST[:12])
                self.assertEqual((code, got), (1, []))

    def test_a_page_is_approved_by_its_own_name(self):
        slug = "invented-page"
        self.assertTrue(approve.names_the_sunday("I approve the Invented Page.", slug, {}))
        self.assertFalse(approve.names_the_sunday("I approve the page.", slug, {}))

    def test_text_changed_since_it_was_shown_is_not_approved(self):
        for shown in ("", "ab12", "ffffffffffff"):
            code, got = self.run_main("--words", "I approve Advent 99", "--shown", shown)
            self.assertEqual((code, got), (1, []))

    def test_only_a_pastor_and_never_over_an_error(self):
        said = ("--words", "I approve Advent 99", "--shown", DIGEST[:12])
        editor = {"name": "An Editor", "role": "editor"}
        self.assertEqual(self.run_main(*said, entry=editor), (1, []))
        self.assertEqual(self.run_main(*said, "--role", "pastor", entry=editor), (1, []))
        self.assertEqual(self.run_main(*said, errors=1), (1, []))
        self.assertEqual(self.run_main(*said, "--force", errors=1), (1, []))


if __name__ == "__main__":
    unittest.main()
