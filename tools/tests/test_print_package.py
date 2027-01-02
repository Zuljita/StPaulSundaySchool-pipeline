"""The download must contain the final files, including browser-produced PDFs."""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from print_pdf import finish_package, whole_week
from stpaul.render import package


class PrintPackage(unittest.TestCase):
    def test_final_pdf_and_paginated_html_replace_the_provisional_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            handouts = root / 'handouts'
            handouts.mkdir()
            html = handouts / '01-test.html'
            html.write_text('Before pagination', encoding='utf-8')
            stamp = (2026, 9, 20, 0, 0, 0)
            archive = package.write(root, 'test', date_time=stamp)
            record = root / 'BUILD-PROVENANCE.json'
            record.write_text(json.dumps({'source_sha256': 'a' * 64,
                'outputs': ['handouts/01-test.html', archive.name]}), encoding='utf-8')
            html.write_text('After pagination', encoding='utf-8')
            pdf = handouts / '01-test.pdf'
            pdf.write_bytes(b'Invented PDF bytes for a packaging test')
            finish_package(handouts, [pdf])
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(z.read('handouts/01-test.pdf'), pdf.read_bytes())
                self.assertEqual(z.read('handouts/01-test.html'), html.read_bytes())
                self.assertTrue(all(i.date_time == stamp for i in z.infolist()))
            provenance = json.loads(record.read_text(encoding='utf-8'))
            self.assertIn('handouts/01-test.pdf', provenance['outputs'])
            self.assertEqual(provenance['source_sha256'], 'a' * 64)
            first = archive.read_bytes(), record.read_bytes()
            finish_package(handouts, [pdf])
            self.assertEqual(first, (archive.read_bytes(), record.read_bytes()))


class WholeWeek(unittest.TestCase):
    """ "Download the whole week" is one PDF of every handout, in order."""

    def sheets(self, root: Path, sizes: dict) -> list:
        from pypdf import PdfWriter
        handouts = root / 'handouts'
        handouts.mkdir()
        pdfs = []
        for name, (pages, width) in sizes.items():
            w = PdfWriter()
            for _ in range(pages):
                w.add_blank_page(width=width, height=792)
            with open(handouts / name, 'wb') as f:
                w.write(f)
            pdfs.append(handouts / name)
        (root / 'BUILD-PROVENANCE.json').write_text(json.dumps({
            'source_sha256': 'a' * 64, 'draft': False,
            'outputs': [f'handouts/{n}' for n in sizes]}), encoding='utf-8')
        return pdfs

    def test_every_handout_is_in_it_once_and_in_numbered_order(self):
        from pypdf import PdfReader
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / '2027-01-03-test'
            root.mkdir()
            # Handed over out of order on purpose; each sheet is a
            # different width so a page can be traced to its handout.
            pdfs = self.sheets(root, {'02-second.pdf': (2, 602), '10-tenth.pdf': (1, 610),
                                      '01-first.pdf': (1, 601)})
            out = whole_week(root / 'handouts', pdfs)
            self.assertEqual(out.name, '2027-01-03-test-whole-week.pdf')
            widths = [int(p.mediabox.width) for p in PdfReader(str(out)).pages]
            self.assertEqual(widths, [601, 602, 602, 610])
            record = json.loads((root / 'BUILD-PROVENANCE.json').read_text(encoding='utf-8'))
            self.assertIn('handouts/2027-01-03-test-whole-week.pdf', record['outputs'])

    def test_the_same_sheets_make_the_same_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / '2027-01-03-test'
            root.mkdir()
            pdfs = self.sheets(root, {'01-first.pdf': (1, 601), '02-second.pdf': (1, 602)})
            first = whole_week(root / 'handouts', pdfs).read_bytes()
            record = (root / 'BUILD-PROVENANCE.json').read_bytes()
            second = whole_week(root / 'handouts', pdfs).read_bytes()
            self.assertEqual(first, second)
            self.assertEqual(record, (root / 'BUILD-PROVENANCE.json').read_bytes())

    def test_sheets_with_no_build_record_get_no_combined_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            handouts = Path(tmp) / 'handouts'
            handouts.mkdir()
            self.assertIsNone(whole_week(handouts, [handouts / '01-x.pdf']))
