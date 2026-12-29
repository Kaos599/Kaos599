"""Regression tests for language ranking and Sunday-based streaks."""
import unittest
from datetime import date, timedelta
from copy import deepcopy
from xml.etree import ElementTree as ET
import refresh_activity as activity
from test_refresh_activity import calendar


def repository(name, sizes):
    edges = [dict(size=size, node=dict(name=lang)) for lang, size in sizes.items()]
    return dict(name=name, stargazerCount=3, forkCount=2,
                languages=dict(edges=edges, totalCount=len(edges)))


def page(repo, more):
    data = dict(nodes=[repo], totalCount=2, pageInfo=dict(hasNextPage=more))
    return dict(data=dict(prs={'issueCount': 72}, issues={'issueCount': 21}, user=dict(createdAt='2025-01-01T00:00:00Z', repositories=data)))


PAGES = [page(repository('Alpha', {'Rust': 10, 'C++': 5}), True),
         page(repository('Beta', {'C++': 10, 'A&B': 5}), False)]


class EngineTests(unittest.TestCase):
    def test_rank_every_language_by_bytes_across_pages(self):
        stats = activity.aggregate(PAGES)
        self.assertEqual((stats.repos, stats.stars, stats.forks), (2, 6, 4))
        self.assertEqual(stats.languages, [('C++', 15), ('Rust', 10), ('A&B', 5)])

    def test_reject_partial_duplicate_and_invalid_responses(self):
        incomplete = deepcopy(PAGES)
        incomplete[1]['data']['user']['repositories']['nodes'][0]['languages']['totalCount'] = 101
        for bad in (PAGES[:1], [PAGES[0]]*2, incomplete, [dict(errors=['failed'])],
                    [PAGES[0], page(repository('Bad', {'Ruby': -1}), False)]):
            with self.assertRaises(ValueError):
                activity.aggregate(bad)

    def test_weekly_boundaries_and_pending_week(self):
        start = date(2025, 12, 21)
        def runs(n):
            return activity.streaks([(start+timedelta(days=i), int(i in (6,7,17,35))) for i in range(n)])
        self.assertEqual(runs(8), (2, 2, 1))
        self.assertEqual(runs(22), (3, 3, 0))
        self.assertEqual(runs(29), (0, 3, 0))
        self.assertEqual(runs(36), (1, 3, 1))

    def test_history_requires_full_years_and_handles_overlap(self):
        days, _ = activity.parse_calendar(calendar())
        earlier = activity.parse_calendar(calendar(date(2025,1,1),365))[0]
        history = activity.combine(days, [earlier], 2025)
        self.assertEqual(len(history), 365+367-4)
        self.assertEqual(history[-367:], days)
        for bad in ([], [earlier[:-1]], [earlier[1:]]):
            with self.assertRaises(ValueError):
                activity.combine(days, bad, 2025)

    def test_engine_and_game_share_the_calendar(self):
        days, _ = activity.parse_calendar(calendar())
        svg, text, grid = activity.snapshot(days, days, activity.aggregate(PAGES))
        ET.fromstring('<svg>'+svg+'</svg>')
        self.assertIn('A&amp;B', svg)
        self.assertIn('C++ 50.0%', text)
        self.assertIn('A&amp;B', text)
        self.assertNotIn('<details>', text)
        self.assertIn('1,001 contributions', text)
        self.assertEqual(sum(grid), 1001)
        self.assertIn('snake', svg)

    def test_full_snapshot_refresh_is_repeatable_and_keeps_partial_inputs_out(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from shutil import copyfile
        pages = PAGES
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'assets').mkdir()
            files = ['README.md','snake.html','assets/activity.svg']
            for name in files:
                copyfile(activity.ROOT/name, root/name)
            def run():
                activity.refresh(root, calendar(), pages, [calendar(date(2025,1,1),365)], date(2026,12,29))
                return [(root/name).read_text() for name in files]
            first = run()
            self.assertEqual(run(), first)
            self.assertIn('72 public pull requests', first[2])
            self.assertNotIn('Streaks, GitHub stats', first[0])
            self.assertEqual(first[0].count('src="assets/activity.svg"'), 1)
            self.assertIn('alt="1,001 contributions', first[0])
            self.assertIn('Longest streak of 2 weeks', first[0])
            self.assertIn('const grid = [1000, 0', first[1])
            ET.fromstring(first[2])
            (root/'snake.html').write_text('broken')
            (root/'README.md').write_text(first[0].replace('1,001 contributions', '999 contributions'))
            with self.assertRaises(ValueError):
                run()
            self.assertIn('999 contributions', (root/'README.md').read_text())

    def test_snake_turns_follow_the_calendar_even_after_refresh(self):
        path, delay, _ = activity.snake_path(([0]*6+[1]+[1]+[0]*6)*26+[0]*7)
        self.assertIn('Q39 196', path)
        self.assertIn('Q39 250', path)
        self.assertIn('Q57 142', path)
        self.assertLess(delay, 23)
        straight, slower, _ = activity.snake_path([0]*371)
        self.assertNotIn('Q', straight)
        self.assertGreater(slower, delay)

    def test_reveal_tracks_the_snake_and_preserves_full_grid_without_motion(self):
        for grid in ([0]*371, ([1]+[0]*12+[1])*26+[0]*7, [7]*371):
            path, lag, stops = activity.snake_path(grid)
            self.assertEqual(stops[0], (0, 0))
            self.assertEqual(stops[-1], (50, 1052))
            self.assertTrue(all(x <= y and a < b for (a,x),(b,y) in zip(stops,stops[1:])))
            self.assertIn('H1040',path)
            self.assertGreater(lag,0)
            self.assertLessEqual(lag * 7, 650)
        days, _ = activity.parse_calendar(calendar())
        art, _, _ = activity.snapshot(days,days,activity.aggregate(PAGES))
        self.assertIn('@keyframes uncover',art)
        self.assertIn('translateX(1052px)',art)
        self.assertEqual(len(ET.fromstring('<svg>'+art+'</svg>').findall('rect[@width="15"]')),367)

    def test_changed_calendar_keeps_text_chart_and_playable_grid_in_sync(self):
        days, _ = activity.parse_calendar(calendar())
        stats = activity.aggregate(PAGES)
        old_svg, _, _ = activity.snapshot(days, days, stats)
        days[-1] = (days[-1][0], 27)
        art, text, grid = activity.snapshot(days, days, stats)
        self.assertIn("1,028 contributions", text)
        self.assertIn("27 this week", text)
        self.assertIn("27 this week", art)
        self.assertEqual(sum(grid), 1028)
        self.assertIn(activity.snake_style(grid), art)
        self.assertNotIn(activity.snake_style(grid), old_svg)
        self.assertIn('fill="'+activity.COLORS[4]+'"', art)
