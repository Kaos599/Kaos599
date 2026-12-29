"""Refresh the profile with python3 scripts/refresh_activity.py from an authenticated gh session.

Only public data is requested. The calendar comes from the signed-out profile.
Run python3 -B -m unittest discover -s scripts to check generation offline.
"""

import json
import re
import subprocess
import sys
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
RANGES = (1, 5, 15, 50, 100)
COLORS = ('#302b2b', '#784323', '#ac5728', '#e27b32', '#ffb255', '#ffe59d')


class Calendar(HTMLParser):
    """GitHub sends its calendar in weekday order, one cell per date."""

    def __init__(self):
        super().__init__()
        self.days = []

    def handle_starttag(self, tag, attrs):
        cell = dict(attrs)
        if tag == 'td' and 'ContributionCalendar-day' in cell.get('class', '').split():
            self.days.append((date.fromisoformat(cell.get('data-date', '')), cell.get('id')))


def parse_calendar(html):
    """Reject partial responses and schema changes before replacing the last good snapshot."""
    parser = Calendar()
    parser.feed(html)
    counts = {
        key: 0 if count == 'No' else int(count.replace(',', ''))
        for key, count in re.findall(r'<tool-tip [^>]*for="([^"]+)"[^>]*>\s*(No|[0-9,]+) contributions? on', html)
    }
    if len({key for _, key in parser.days}) != len(parser.days):
        raise ValueError('Duplicate calendar cell')
    days = sorted((day, counts.get(key, -1)) for day, key in parser.days)
    heading = re.search(r'id="js-contribution-activity-description"[^>]*>\s*([\d,]+)\s+contributions?\b', html)
    if not heading or not 365 <= len(days) <= 371:
        raise ValueError('Missing GitHub calendar or total')
    total = int(heading[1].replace(',', ''))
    if total != sum(count for _, count in days):
        raise ValueError('Daily contribution counts do not match total')
    for i, (day, count) in enumerate(days):
        if day != days[0][0] + timedelta(days=i) or count < 0:
            raise ValueError(f'Invalid contribution day at {day}')
    return days, total


def replace_block(text, content):
    """Keep the illustration and README prose outside the generated block intact."""
    start, end = '<!-- activity -->', '<!-- /activity -->'
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
        raise ValueError('Expected exactly one activity block')
    return text.split(start)[0] + start + '\n' + content + '\n' + end + text.split(end)[1]


QUERY = """query($endCursor:String) {
  prs: search(type:ISSUE, query:"author:Kaos599 is:public is:pr", first:1) { issueCount }
  issues: search(type:ISSUE, query:"author:Kaos599 is:public is:issue", first:1) { issueCount }
  user(login:"Kaos599") {
    createdAt
    repositories(first:50, after:$endCursor, ownerAffiliations:[OWNER], privacy:PUBLIC, isFork:false, orderBy:{field:NAME,direction:ASC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        name stargazerCount forkCount
        languages(first:100) { totalCount edges { size node { name } } }
      }
    }
  }
}"""


class Stats(NamedTuple):
    """Public, owner-only totals, excluding forks."""
    repos: int
    stars: int
    forks: int
    languages: list
    prs: int
    issues: int


def number(value):
    """Reject partial or malformed responses instead of silently counting zero."""
    if type(value) is not int or value < 0:
        raise ValueError('Invalid GitHub count')
    return value


def aggregate(pages):
    """Count every byte once, even when the same language spans many repos."""
    names, sizes = set(), Counter()
    stars = forks = 0
    for index, page in enumerate(pages):
        if page.get('errors'):
            raise ValueError('Incomplete GitHub response')
        connection = page['data']['user']['repositories']
        if connection['pageInfo']['hasNextPage'] != (index < len(pages)-1):
            raise ValueError('Missing repository page')
        for repo in connection['nodes']:
            if repo['name'] in names:
                raise ValueError('Duplicate repository')
            names.add(repo['name'])
            stars += number(repo['stargazerCount'])
            forks += number(repo['forkCount'])
            languages = repo['languages']
            if len(languages['edges']) != languages['totalCount']:
                raise ValueError('Incomplete language breakdown')
            for edge in languages['edges']:
                sizes[edge['node']['name']] += number(edge['size'])
    if not names or not sum(sizes.values()) or any(
        page['data']['user']['repositories']['totalCount'] != len(names) for page in pages
    ):
        raise ValueError('Incomplete repository totals')
    data = pages[0]['data']
    ranking = sorted(sizes.items(), key=lambda item: (-item[1], item[0]))
    return Stats(len(names), stars, forks, ranking,
                 number(data['prs']['issueCount']), number(data['issues']['issueCount']))


def combine(days, past, joined):
    """Verify full historical years. Give overlapping dates to the freshest calendar."""
    full = {}
    for year, series in zip(range(joined, days[-1][0].year), past):
        if series[0][0] != date(year, 1, 1) or series[-1][0] != date(year, 12, 31):
            raise ValueError(f'Incomplete history for {year}')
        full.update(series)
    if len(past) != days[-1][0].year - joined:
        raise ValueError('Missing historical year')
    full.update(days)
    history = sorted(full.items())
    if len(history) != (days[-1][0] - history[0][0]).days + 1:
        raise ValueError('Gap in contribution history')
    return history


def streaks(history):
    """Count consecutive Sunday weeks. An open, empty week gets a grace period."""
    weekly = Counter()
    for day, count in history:
        weekly[day - timedelta(days=(day.weekday()+1) % 7)] += count
    counts = list(weekly.values())
    current = best = 0
    for count in counts if counts[-1] else counts[:-1]:
        current = current + 1 if count else 0
        best = max(best, current)
    return current, best, counts[-1]


def snake_route(start, count):
    """Visit each real date once, winding through three interlocking bands."""
    # The outside weeks may be incomplete. Enter on the first real day and
    # leave on the last, using only the 51 full weeks for the switchbacks.
    yield from range(start, 7)
    for band in range(3):
        weeks = range(51, 0, -1) if band == 1 else range(1, 52)
        for week in weeks:
            # Adjacent columns share the row where the snake turns. Stagger
            # the pairs at the top and bottom so every turn has a neighbor.
            top = (1, 0, 2, 1, 1, 0, 0, 2, 1, 0)[(week//2) % 10]
            bottom = (4, 5, 6, 4, 5, 5, 6, 5, 4)[((week-1)//2) % 9]
            rows = (range(bottom, 7), range(top+1, bottom), range(top+1))[band]
            for row in reversed(rows) if week % 2 else rows:
                yield 7*week + row
    yield from range(52*7, start+count)


def snake_trace(start, count):
    """Use one centerline for the head and a square-ended, stepped SVG mask."""
    points = [(38.5 + 18*(i//7), 142.5 + 18*(i%7)) for i in snake_route(start, count)]
    # Three off-grid steps at either end let the snake enter and exit cleanly.
    x, y = points[0]
    commands = [f'M{x-54} {y}', f'H{x}']
    last_x, last_y = points[-1]
    for nx, ny in points[1:] + [(last_x+54, last_y)]:
        command = f'H{nx}' if y == ny else f'V{ny}'
        # Combine straight hops without changing path length or the reveal clock.
        if command[0] == commands[-1][0]:
            commands[-1] = command
        else:
            commands.append(command)
        y = ny
    path = ' '.join(commands)
    # Outline only real days, including partial weeks at either end.
    first_y = 135 + 18*start
    last_y = 135 + 18*(start + count - 52*7)
    steps = len(points) - 1 + 6
    length = steps * 18
    # Each hop takes 45 ms. The last quarter of every cycle holds the full year.
    return f"""<path fill="url(#ghosts)" d="M31 {first_y}H49V135H985V{last_y}H967V261H31Z"/>
<mask id="trail" mask-type="alpha" maskUnits="userSpaceOnUse" x="30" y="134" width="954" height="125">
  <path d="{path}" fill="none" stroke="white" stroke-width="17" stroke-linecap="square"/>
</mask>
<style>
  #still {{ --cycle:{steps*60}ms }}
  .snake {{ offset-path:path("{path}") }}
  @media (prefers-reduced-motion:no-preference) {{
    @supports (offset-path:path("M0 0H1")) {{
      .days {{ mask:url(#trail) }}
      #trail path {{
        stroke-dasharray:{length};
        animation: visit var(--cycle) steps({steps}, end) infinite;
      }}
      @keyframes visit {{
        0% {{ stroke-dashoffset:{length} }}
        75%,100% {{ stroke-dashoffset:0 }}
      }}
    }}
  }}
</style>"""


def language_shares(languages):
    """Use the same ranked byte shares for the chart and the image alternative."""
    total = sum(size for _, size in languages)
    visible = languages[:7]
    if len(languages) > 7:
        visible.append(('Other', sum(size for _, size in languages[7:])))
    return [(name, size/total) for name, size in visible]


def percentage(share):
    """Keep nonzero shares visible at the chart’s display precision."""
    return f'{share:.1%}' if share >= .001 else '<0.1%'


# Only the visible ranks are embedded. See Devicon-LICENSE.txt for third-party glyphs.
LANGUAGE_ICONS = json.loads(Path(__file__).with_name('language-icons.json').read_text())
CODE_ICON = '<path d="M8 4 0 12l8 8 2-2-6-6 6-6zm8 0-2 2 6 6-6 6 2 2 8-8Z"/>'


def language_chart(shares, compact=False):
    """Keep the bar, names, glyphs and percentages in the same rank order."""
    palette = ['#ffc579', '#94d3c8', '#ed8957', '#c1a7ef', '#d8dc82', '#7fb2eb', '#f6a7b3', '#ab9990']
    start, top, span = (22, 467, 468) if compact else (350, 397, 634)
    for i, (name, share) in enumerate(shares):
        color = palette[i]
        width = span * share
        yield f'<rect x="{start:.2f}" y="{top}" width="{width:.2f}" height="20" fill="{color}"/>'
        start += width
        x, y = (22, 534 + 46*i) if compact else (350 + 334*(i//4), 456 + 35*(i%4))
        icon = LANGUAGE_ICONS.get(name, CODE_ICON)
        scale, pad, end = (1.35, 47, 468) if compact else (1, 31, 300)
        yield f'<g transform="translate({x} {y-17*scale:g}) scale({scale})" fill="{color}" aria-hidden="true">{icon}</g>'
        label = escape(name if len(name) <= 16 else name[:15]+'…')
        percent = escape(percentage(share))
        yield f'<text x="{x+pad}" y="{y}">{label}</text>'
        yield f'<text x="{x+end}" y="{y}" fill="{color}" text-anchor="end">{percent}</text>'


def snapshot(days, history, stats, compact=False):
    """Build the visual, its text equivalent and the playable grid from the same days."""
    first, last = days[0][0], days[-1][0]
    total = sum(n for _, n in days)
    current, best, week_total = streaks(history)
    offset = (first.weekday()+1) % 7
    if len(days)+offset > 371:
        raise ValueError('Calendar exceeds 53 weeks')
    grid = [0]*371
    summary = (f'{total:,} contributions from {first:%d %b %Y} to {last:%d %b %Y}. '
               f'{week_total:,} this week. Current streak of {current} weeks. Longest streak of {best} weeks.')
    shares = language_shares(stats.languages)
    account = (f'{stats.stars:,} stars and {stats.forks:,} forks across {stats.repos} public repositories. '
               f'I’ve opened {stats.prs:,} public pull requests and {stats.issues:,} public issues.')
    parts = [f'<desc id="desc">{summary} {account}</desc>']
    scores = [(22, 82), (277, 82), (22, 172), (277, 172)] if compact else [(30, 83), (324, 83), (548, 83), (790, 83)]
    for (x, y), value in zip(scores, (total, week_total, current, best)):
        parts.append(f'<text x="{x}" y="{y}" class="score">{value:,}</text>')
    counts = [(91, 386), (256, 386), (421, 386)] if compact else [(272, 408), (272, 483), (272, 558)]
    anchor = 'middle' if compact else 'end'
    for (x, y), value in zip(counts, (stats.repos, stats.stars, stats.forks)):
        parts.append(f'<text x="{x}" y="{y}" class="count" text-anchor="{anchor}">{value:,}</text>')
    for i, color in enumerate(COLORS):
        label = (0, *RANGES)[i]
        x, y = (22 + 77*i, 308) if compact else (30 + 95*i, 319)
        parts.append(f'<rect x="{x}" y="{y-14}" width="14" height="14" fill="{color}"/>')
        parts.append(f'<text x="{x+19}" y="{y}">{label}{"+" if label else ""}</text>')
    cells = {color: [] for color in COLORS}
    for i, (day, count) in enumerate(days, offset):
        grid[i] = count
        week, row = divmod(i, 7)
        x = 31 + 18*week
        if not compact and day.day == 1 and week <= 50:
            parts.append(f'<text x="{x}" y="280">{day:%b}</text>')
        color = COLORS[bisect_right(RANGES, count)]
        cells[color].append(f'M{x} {135+18*row}h15v15h-15Z')
    parts.extend(language_chart(shares, compact))
    if compact:
        parts.append('<g transform="translate(7 134) scale(.49)">')
    parts.append('<g class="days">')
    for color, squares in cells.items():
        if squares:
            parts.append(f'<path fill="{color}" d="{"".join(squares)}"/>')
    parts.extend(['</g>', snake_trace(offset, len(days))])
    if compact:
        parts.append('</g>')
    legend = ', '.join(f'{name} {percentage(share)}' for name, share in shares)
    alt = escape(f'{summary} {account} Languages by bytes, excluding forks. {legend}.')
    text = (
        '[<picture><source media="(max-width: 700px) and (prefers-reduced-motion: reduce)" srcset="assets/activity-mobile.svg#still">'
        '<source media="(max-width: 700px)" srcset="assets/activity-mobile.svg">'
        '<source media="(prefers-reduced-motion: reduce)" srcset="assets/activity.svg#still">'
        f'<img src="assets/activity.svg" alt="{alt}" width="100%"></picture>]'
        '(https://github.com/Kaos599?tab=overview)\n\n'
        f'**{total:,} contributions** · {first:%d %b %Y} – {last:%d %b %Y} · **{week_total:,}** this week'
    )
    return '\n'.join(parts), text, grid


def pin_charts(root, revision):
    """Use immutable URLs so both layouts always match the visible totals."""
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('Expected a full Git commit ID')
    readme = root/'README.md'
    text = readme.read_text()
    for name in ('activity', 'activity-mobile'):
        path = f'assets/{name}.svg'
        if text.count(f'"{path}"') != 1 or text.count(f'"{path}#still"') != 1:
            raise ValueError('Refresh the chart references before pinning them')
        url = f'https://raw.githubusercontent.com/Kaos599/Kaos599/{revision}/{path}'
        text = text.replace(f'"{path}', f'"{url}')
    readme.write_text(text)


def refresh(root, calendar, pages, past, today):
    """Check all inputs and markers before updating either layout, the README or the game."""
    days, _ = parse_calendar(calendar)
    if days[-1][0] not in (today, today - timedelta(days=1)):
        raise ValueError('Stale calendar')
    stats = aggregate(pages)
    joined = date.fromisoformat(pages[0]['data']['user']['createdAt'][:10]).year
    history = combine(days, [parse_calendar(page)[0] for page in past], joined)
    svg, md, grid = snapshot(days, history, stats)
    mobile, _, _ = snapshot(days, history, stats, compact=True)
    game = '<script>const grid = ' + json.dumps(grid) + ';</script>'
    updates = {
        root/'assets/activity.svg': svg,
        root/'assets/activity-mobile.svg': mobile,
        root/'snake.html': game,
        root/'README.md': md,
    }
    rendered = {path: replace_block(path.read_text(), body) for path, body in updates.items()}
    for path, content in rendered.items():
        path.write_text(content)


def fetch_calendar(year=None):
    """Use the same anonymous view a visitor sees, even when gh has private access."""
    url = 'https://github.com/users/Kaos599/contributions'
    if year:
        url += f'?from={year}-01-01&to={year}-12-31'
    with urlopen(url, timeout=25) as response:
        return response.read().decode()


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--pin':
        pin_charts(ROOT, sys.argv[2])
        sys.exit(0)
    if len(sys.argv) != 1:
        sys.exit('Usage: refresh_activity.py [--pin COMMIT]')
    pages = json.loads(subprocess.check_output(
        ['gh', 'api', 'graphql', '--paginate', '--slurp', '-f', 'query='+QUERY], timeout=90))
    calendar = fetch_calendar()
    joined = date.fromisoformat(pages[0]['data']['user']['createdAt'][:10]).year
    end = parse_calendar(calendar)[0][-1][0].year
    past = [fetch_calendar(year) for year in range(joined, end)]
    refresh(ROOT, calendar, pages, past, datetime.now(timezone.utc).date())
