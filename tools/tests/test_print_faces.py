"""A sheet printed in the wrong type must stop the run, in either design."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from print_pdf import (REQUIRED_FACES, THEMED_FACES, PrintError, check_faces,
                       faces_for)
from stpaul.render.sheet import stylesheet


class PrintFaces(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def built(self, themed):
        css = self.root / "_assets" / "tokens" / "sheet.css"
        css.parent.mkdir(parents=True, exist_ok=True)
        css.write_text(stylesheet(themed), encoding="utf-8")
        return faces_for(self.root)

    def pdf(self, *faces):
        path = self.root / "sheet.pdf"
        path.write_bytes(b"".join(b"/BaseFont /ABCDEF+%s-Regular " % f.encode()
                                  for f in faces))
        return path

    def test_the_stylesheet_decides_which_faces_are_required(self):
        self.assertEqual(self.built(themed=True), THEMED_FACES)
        self.assertEqual(self.built(themed=False), REQUIRED_FACES)

    def test_no_stylesheet_keeps_the_original_requirement(self):
        self.assertEqual(faces_for(self.root), REQUIRED_FACES)

    def test_each_design_passes_in_its_own_faces(self):
        for faces in (THEMED_FACES, REQUIRED_FACES):
            check_faces(self.pdf(*faces), faces)

    def test_neither_design_passes_in_the_others_faces(self):
        for printed, needed in ((REQUIRED_FACES, THEMED_FACES),
                                (THEMED_FACES, REQUIRED_FACES)):
            with self.assertRaises(PrintError):
                check_faces(self.pdf(*printed), needed)

    def test_one_missing_face_or_a_fallback_stops_it(self):
        for faces in (("PlayfairDisplay",), ("Inter",), ("Georgia", "SegoeUI")):
            with self.assertRaises(PrintError):
                check_faces(self.pdf(*faces), THEMED_FACES)


if __name__ == "__main__":
    unittest.main()
