"""Offline checks for the public profile's activity refresh."""

import re
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import refresh_activity as activity


def calendar(start=date(2025, 12, 28), count=367):
    """Build a year of public cells, in GitHub's weekday order."""
    cells = ['<h2 id="js-contribution-activity-description">1,001 contributions</h2>']
    for day in sorted(range(count), key=lambda n: n % 7):
        amount = {0: '1,000 contributions', 7: '1 contribution'}.get(day, 'No contributions')
        cells.append(f'<td class="ContributionCalendar-day" data-date="{start + timedelta(days=day)}" id="day-{day}"></td>')
        cells.append(f'<tool-tip for="day-{day}">{amount} on that day.</tool-tip>')
    return ''.join(cells)


class RefreshActivity(unittest.TestCase):
    stats = activity.Stats(2, 1234, 50, [('Rust', 20)], 78, 25)
    block = '<!-- activity -->old<!-- /activity -->'
    svg = '<svg>' + block + '</svg>'
    md = 'Introduction\n' + block + '\nFooter'

    def test_both_outputs_match_and_refresh_is_idempotent(self):
        days, _ = activity.parse_calendar(calendar())
        graphic, body, _ = activity.snapshot(days, days, self.stats)
        art = activity.replace_block(self.svg, graphic)
        text = activity.replace_block(self.md, body)
        self.assertIn('1,001 contributions', text)
        self.assertIn('1,234 stars and 50 forks', text)
        self.assertTrue(text.startswith('Introduction\n') and text.endswith('\nFooter'))
        self.assertIn("1,001 contributions", art)
        self.assertEqual((art, text), (activity.replace_block(art, graphic), activity.replace_block(text, body)))
        paths = ElementTree.fromstring(art).findall('.//g[@class="days"]/path')
        cells = {}
        for path in paths:
            for x, y in re.findall(r'M(\d+) (\d+)h15v15h-15Z', path.get('d')):
                self.assertNotIn((int(x), int(y)), cells)
                cells[int(x), int(y)] = path.get('fill')
        self.assertEqual(len(cells), len(days))
        for i, (_, count) in enumerate(days):
            col, row = divmod(i, 7)
            level = sum(count >= cutoff for cutoff in activity.RANGES)
            self.assertEqual(cells[31 + 18*col, 135 + 18*row], activity.COLORS[level])

    def test_invalid_calendar_never_replaces_snapshot(self):
        page = calendar()
        for bad in (page[:1000], page.replace('1,001','1,002'), page.replace('2025-12-29','2025-12-28'),
                    page.replace('for="day-2"', 'for="unmatched"'), page.replace('id="day-2"', 'id="day-3"')):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                activity.parse_calendar(bad)

    def test_invalid_markers(self):
        for bad in ('missing', self.md * 2):
            with self.assertRaises(ValueError):
                activity.replace_block(bad, 'summary')

    def test_stale_response_leaves_last_good_profile_intact(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'assets').mkdir()
            readme, graphic = root / 'README.md', root / 'assets/activity.svg'
            readme.write_text(self.md)
            graphic.write_text(self.svg)
            with self.assertRaises(ValueError):
                activity.refresh(root, calendar(), [], [], date(2027, 1, 10))
            self.assertEqual(readme.read_text(), self.md)
            self.assertEqual(graphic.read_text(), self.svg)


if __name__ == '__main__':
    unittest.main()
