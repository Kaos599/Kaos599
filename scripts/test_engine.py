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
            files = ['README.md','snake.html','assets/activity.svg','assets/activity-mobile.svg']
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
            revision = 'abcde123' * 5
            activity.pin_charts(root, revision)
            pinned = (root/'README.md').read_text()
            for name in ('activity', 'activity-mobile'):
                url = f'https://raw.githubusercontent.com/Kaos599/Kaos599/{revision}/assets/{name}.svg'
                self.assertIn(url+'#still', pinned)
                self.assertIn(url+'"', pinned)
            self.assertEqual(run(), first)
            with self.assertRaises(ValueError):
                activity.pin_charts(root, 'main')
            self.assertEqual((root/'README.md').read_text(), first[0])
            self.assertIn('Longest streak of 2 weeks', first[0])
            self.assertIn('const grid = [1000, 0', first[1])
            for graphic in first[2:]:
                ET.fromstring(graphic)
                self.assertIn('C++', graphic)
                self.assertIn('1,001 contributions', graphic)
                self.assertIn(activity.LANGUAGE_ICONS['C++'], graphic)
            (root/'snake.html').write_text('broken')
            (root/'README.md').write_text(first[0].replace('1,001 contributions', '999 contributions'))
            with self.assertRaises(ValueError):
                run()
            self.assertIn('999 contributions', (root/'README.md').read_text())

    def test_route_visits_each_calendar_cell_once_without_diagonal_jumps(self):
        for start in range(7):
            for count in range(365, 372-start):
                with self.subTest(start=start, count=count):
                    route = list(activity.snake_route(start, count))
                    self.assertEqual(sorted(route), list(range(start, start+count)))
                    self.assertEqual(route[0], start)
                    self.assertEqual(route[-1], start+count-1)
                    for a, b in zip(route, route[1:]):
                        self.assertEqual(abs(a//7-b//7) + abs(a%7-b%7), 1)

    def test_trace_combines_straight_runs_even_for_partial_weeks(self):
        for start in range(7):
            for count in range(365, 372-start):
                with self.subTest(start=start, count=count):
                    art = activity.snake_trace(start, count)
                    path = ET.fromstring('<svg>'+art+'</svg>').find('mask/path')
                    self.assertNotRegex(path.get('d'), r'([HV])[0-9.]+ \1')
                    self.assertIn(f'steps({count+5}, end)', art)

    def test_head_and_reveal_share_one_route_and_one_step_per_day(self):
        days, _ = activity.parse_calendar(calendar())
        art, _, _ = activity.snapshot(days, days, activity.aggregate(PAGES))
        svg = ET.fromstring('<svg>'+art+'</svg>')
        mask = svg.find('.//mask/path')
        self.assertIsNotNone(mask)
        self.assertIn('offset-path:path("'+mask.get('d')+'")', art)
        self.assertIn('steps(372, end)', art)
        self.assertEqual(svg.find('.//mask').get('mask-type'), 'alpha')
        paths = svg.findall('.//g[@class="days"]/path')
        self.assertLessEqual(len(paths), len(activity.COLORS))
        self.assertEqual(sum(path.get('d').count('M') for path in paths), len(days))
        self.assertNotIn('uncover',art)
        # Tuesday ends the fixture year. Leave the last four positions empty.
        self.assertIn('H985V189H967', svg.find('path[@fill="url(#ghosts)"]').get('d'))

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
        self.assertEqual(art.split('<mask')[1], old_svg.split('<mask')[1])
        self.assertIn('fill="'+activity.COLORS[4]+'"', art)

    def test_language_icons_follow_the_name_across_rank_changes(self):
        names = ['TypeScript', 'Kotlin', 'Rust', 'Python', 'TLA', 'Jupyter Notebook', 'JavaScript', 'Other']
        def glyphs(order):
            art = ''.join(activity.language_chart([(name, 1/8) for name in order]))
            root = ET.fromstring('<svg>'+art+'</svg>')
            self.assertNotIn('href=', art)
            self.assertEqual(len(root.findall('g')), len(order))
            return {name: b"".join(map(ET.tostring, group)) for name, group in zip(order, root.findall('g'))}
        first = glyphs(names)
        self.assertEqual(len(set(first.values())), 8)
        self.assertEqual(first, glyphs(names[::-1]))
        self.assertNotIn(glyphs(['A&B'])['A&B'], first.values())

    def test_mobile_activity_includes_same_days_and_language_shares(self):
        days, _ = activity.parse_calendar(calendar())
        stats = activity.aggregate(PAGES)
        svg, text, grid = activity.snapshot(days, days, stats, compact=True)
        self.assertIn('assets/activity-mobile.svg#still', text)
        self.assertIn('assets/activity-mobile.svg"', text)
        self.assertIn('A&amp;B', svg)
        self.assertIn('50.0%', svg)
        desktop, _, expected = activity.snapshot(days, days, stats)
        self.assertEqual(grid, expected)
        self.assertEqual(desktop.split('<g class="days">')[1], svg.split('<g class="days">')[1].removesuffix('\n</g>'))

    def test_major_languages_ship_local_vectors_and_new_leaders_get_icons(self):
        major = ['Java','C','C++','C#','Go','Ruby','PHP','Swift','Dart','R','Lua','Scala',
                 'HTML','CSS','Shell','PowerShell','SQL','Elixir','Haskell','Objective-C',
                 'PLpgSQL','Typst','AutoHotkey','Dockerfile','Batchfile','CMake']
        for name in major:
            self.assertIn(name, activity.LANGUAGE_ICONS)
        for name, icon in activity.LANGUAGE_ICONS.items():
            for el in ET.fromstring('<svg>'+icon+'</svg>').iter():
                self.assertIn(el.tag, ('svg','g','path','circle','rect','ellipse','polygon'))
                self.assertTrue(all(not key.startswith('on') and 'href' not in key and 'url(' not in val
                                    for key,val in el.attrib.items()))
        shares = activity.language_shares([('Go', 92)] + [(n,1) for n in major[:8]])
        for compact in (True, False):
            art = ''.join(activity.language_chart(shares, compact))
            self.assertIn(activity.LANGUAGE_ICONS['Go'], art)
            self.assertIn('92.0%', art)
            self.assertNotIn(activity.LANGUAGE_ICONS['Swift'], art)
            self.assertIn('Other', art)
            self.assertNotIn(activity.CODE_ICON, art)
