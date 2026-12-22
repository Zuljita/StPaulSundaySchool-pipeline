"""Exercise actual browser layout with invented, deliberately oversized sheets."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fit_check
import paginate
from stpaul import browser
from stpaul.render import sheet


class Pagination(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            browser.find_browser()
        except browser.BrowserError as exc:
            import os
            if os.environ.get('GITHUB_ACTIONS') == 'true':
                raise
            raise unittest.SkipTest(str(exc))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='stpaul-pagination-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        sheet.write_assets(self.root)

    def write(self, body, name='01-test.html'):
        heading = sheet._running_header('Test piece', 'Test date')
        footer = sheet._footer('Test piece', 'Page 1 of 1', ['Invented credit.'])
        markup = sheet.DOC.format(title='Pagination test', source_hash='a' * 64,
            assets=sheet.ASSET_DIR, stylesheet=sheet.STYLESHEET_NAME,
            continuation=f'<template id="continuation-header">{heading}</template>',
            pages=sheet._page(heading + body + footer, draft=True))
        path = self.root / name
        path.write_text(markup, encoding='utf-8')
        return path

    def assert_fits(self):
        rows = fit_check.measure(self.root)
        self.assertTrue(rows)
        for row in rows:
            self.assertNotIn('error', row)
            for key in ('over', 'footOver', 'onFoot', 'sideways'):
                self.assertLessEqual(row[key], fit_check.TOLERANCE_PX, row)

    def test_continuations_preserve_text_steps_credits_and_are_repeatable(self):
        steps = []
        for i in range(9):
            prose = f'Unique-block-{i} ' + 'Invented example words for a long lesson step. ' * 25
            steps.append(f'<div class="step" id="step-{i}"><div class="when">{i}</div>'
                         f'<div class="what"><p>{prose}</p></div></div>')
        path = self.write('<div class="stack stack-lg"><h2>Lesson steps</h2>' + ''.join(steps) + '</div>')
        original = path.read_bytes()
        rows = paginate.prepare(self.root)
        self.assertGreater(rows[0]['pages'], 1)
        output = path.read_text(encoding='utf-8')
        pages = output.split('<section class="page')[1:]
        for step in steps:
            self.assertEqual(output.count(step), 1)
            self.assertEqual(sum(step in page for page in pages), 1)
        self.assertEqual(output.count('Invented credit.'), 1)
        self.assertEqual(output.count('draft-mark'), len(pages))
        for i, page in enumerate(pages, 1):
            self.assertIn(f'Page {i} of {len(pages)}', page)
        self.assert_fits()
        first = path.read_bytes()
        paginate.prepare(self.root)
        self.assertEqual(first, path.read_bytes())
        path.write_bytes(original)
        paginate.prepare(self.root)
        self.assertEqual(first, path.read_bytes())

    def test_columns_preserve_every_block_and_heading_stays_with_text(self):
        paragraphs = ''.join(f'<div><h2>Heading-{i}</h2><p>Paragraph-{i} ' +
                             'Invented body words. ' * 35 + '</p></div>' for i in range(16))
        path = self.write('<div class="frame"><aside class="rail"><p>Rail text.</p></aside>'
                          '<div class="stack">' + paragraphs + '</div></div>')
        paginate.prepare(self.root)
        output = path.read_text(encoding='utf-8')
        pages = output.split('<section class="page')[1:]
        for i in range(16):
            self.assertEqual(output.count(f'Heading-{i}</h2>'), 1)
            self.assertEqual(output.count(f'Paragraph-{i} '), 1)
            self.assertTrue(any(f'Heading-{i}</h2>' in p and f'Paragraph-{i} ' in p for p in pages))
        self.assertEqual(output.count('Rail text.'), 1)
        self.assert_fits()

    def test_a_long_rail_does_not_push_its_neighbour_off_the_sheet(self):
        rail = ''.join(f'<p>Rail-{i} ' + 'Invented words. ' * 12 + '</p>' for i in range(20))
        main = ''.join(f'<p>Main-{i} ' + 'Invented words. ' * 40 + '</p>' for i in range(20))
        path = self.write(f'<div class="frame"><aside class="rail">{rail}</aside>'
                          f'<div class="stack">{main}</div></div><p>After both.</p>')
        paginate.prepare(self.root)
        output = path.read_text(encoding='utf-8')
        pages = output.split('<section class="page')[1:]
        self.assertGreater(len(pages), 1)
        self.assertIn('Rail-0 ', pages[0])
        self.assertIn('Main-0 ', pages[0])
        for name in ('Rail', 'Main'):
            at = [output.index(f'{name}-{i} ') for i in range(20)]
            self.assertEqual(at, sorted(at))
            self.assertTrue(all(output.count(f'{name}-{i} ') == 1 for i in range(20)))
        self.assertGreater(output.index('After both.'), output.index('Rail-19 '))
        self.assertNotIn('data-side', output)
        self.assert_fits()

    def test_the_last_line_of_a_section_is_not_left_alone_on_a_sheet(self):
        # However far down the sheet the section starts, it never leaves one
        # paragraph by itself on either side of the break.
        for lead in range(14, 26):
            before = ''.join(f'<p>Lead-{i} ' + 'Invented words. ' * 10 + '</p>'
                             for i in range(lead))
            cols = ''.join(f'<p>Col-{i} ' + 'Invented words. ' * 12 + '</p>' for i in range(6))
            path = self.write(f'<div class="stack">{before}<div><h2 class="ttl">Section</h2>'
                              f'<div class="cols">{cols}</div></div></div>')
            paginate.prepare(self.root)
            output = path.read_text(encoding='utf-8')
            for page in output.split('<section class="page')[1:]:
                here = sum(f'Col-{i} ' in page for i in range(6))
                self.assertNotEqual(here, 1, f'{lead} paragraphs before the section')
                self.assertEqual('Col-0 ' in page, 'Section</h2>' in page)

    def handout(self, questions):
        rail = '<div class="navy"><p class="verse">Invented verse.</p></div><div><p>Invented closing.</p></div>'
        asked = ''.join(f'<div><h2 class="ttl">Part-{i} </h2><p>An invented question?</p>'
                        '<div class="lines"><span></span><span class="more"></span></div></div>'
                        for i in range(questions))
        body = (sheet._frame('<p>Invented rail.</p>', '<p>Invented first page.</p>')
                + '</div></section><section class="page"><div class="inner">'
                + sheet._running_header('Test piece', 'Test date')
                + sheet._frame(rail, asked, second=True))
        return self.write(body, '07-test-student-handout.html')

    def test_a_long_handout_sets_its_activities_side_by_side_to_keep_two_pages(self):
        path = self.handout(16)
        paginate.prepare(self.root)
        output = path.read_text(encoding='utf-8')
        self.assertEqual(output.count('<section class="page'), 2)
        self.assertIn('abreast', output)
        for i in range(16):
            self.assertEqual(output.count(f'Part-{i} '), 1)
        self.assert_fits()
        self.assertEqual(fit_check.too_long(fit_check.measure(self.root)), [])

    def test_a_handout_that_fits_keeps_its_rail(self):
        path = self.handout(4)
        paginate.prepare(self.root)
        self.assertNotIn('abreast', path.read_text(encoding='utf-8'))

    def test_a_handout_over_two_pages_fails_the_fit_check(self):
        self.handout(60)
        paginate.prepare(self.root)
        self.assertEqual(len(fit_check.too_long(fit_check.measure(self.root))), 1)

    def test_a_line_over_the_footer_fails_the_fit_check(self):
        """It is inside the page box, so nothing else notices it."""
        path = self.write('<p style="position:absolute;bottom:0.36in">Invented line.</p>')
        rows = fit_check.measure(self.root)
        self.assertGreater(rows[0]['onFoot'], fit_check.TOLERANCE_PX)

    def test_oversized_atomic_block_leaves_entire_directory_untouched(self):
        good = self.write('<p>Short invented example.</p>')
        bad = self.write('<div class="step"><div class="when">1</div><div class="what"><p>' +
                         'An indivisible invented step. ' * 1500 + '</p></div></div>', '02-too-tall.html')
        before = {p: p.read_bytes() for p in (good, bad)}
        with self.assertRaisesRegex(browser.BrowserError, 'whole step block cannot fit'):
            paginate.prepare(self.root)
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_missing_fonts_fail_instead_of_measuring_fallback_type(self):
        path = self.write('<p>Short invented example.</p>')
        for font in self.root.rglob('*.woff2'):
            font.unlink()
        before = path.read_bytes()
        with self.assertRaisesRegex(browser.BrowserError, 'fonts failed'):
            paginate.prepare(self.root)
        self.assertEqual(before, path.read_bytes())

    def test_missing_pages_cannot_pass_the_independent_fit_check(self):
        (self.root / '01-empty.html').write_text('<html><body>Not a sheet</body></html>', encoding='utf-8')
        rows = fit_check.measure(self.root)
        self.assertEqual(len(rows), 1)
        self.assertIn('No printable pages', rows[0]['error'])


if __name__ == '__main__':
    unittest.main()
