"""Refresh the profile with python3 scripts/refresh_activity.py from an authenticated gh session.

Only public data is requested. The calendar comes from the signed-out profile.
Run python3 -B -m unittest discover -s scripts to check generation offline.
"""

import json
import re
import subprocess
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


def snake_path(grid):
    """Round the turns at each week's peak and keep the segments one pixel cell apart."""
    y = 196
    path = ['M-12 196']
    # The head runs for half of a 13-second cycle. Track horizontal progress
    # by distance along the actual path, including time spent moving vertically.
    extra = 0
    stops = [(0, 0)]
    for week in range(53):
        values = grid[week*7:week*7+7]
        if not max(values):
            continue
        target = 142 + 18*values.index(max(values))
        if y == target:
            continue
        x = 39 + 18*week
        bend = 6 if target > y else -6
        path.append(f'H{x-6}Q{x} {y} {x} {y+bend}V{target-bend}Q{x} {target} {x+6} {target}')
        # Each rounded corner replaces 12 straight pixels with a 9.74 px curve.
        before = x + 12 - 6
        stops.append((before + extra, before))
        extra += abs(target-y) - 4.52
        stops.append((before + 12 + extra, before + 12))
        y = target
    length = 1052 + extra
    delay = round(14 * 6500 / length, 2)
    timing = [(round(50*distance/length, 3), dx) for distance, dx in stops]
    return ' '.join(path) + ' H1040', delay, timing + [(50, 1052)]


def snake_style(grid):
    """Move the dark grid away just behind the snake, then hold the complete year."""
    route, lag, timing = snake_path(grid)
    frames = [f'  {percent}% {{transform:translateX({x}px)}}' for percent, x in timing]
    return '\n'.join([
        '<style>', f'.snake {{offset-path:path("{route}"); --lag:{lag}ms}}',
        '@keyframes uncover {', *frames,
        '  91% {transform:translateX(1052px)}',
        '  91.1%, 100% {transform:translateX(0)}', '}', '</style>'
    ])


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


def language_chart(shares):
    """Render the ranked language bar and legend."""
    palette = ['#ffc579', '#94d3c8', '#ed8957', '#c1a7ef', '#d8dc82', '#7fb2eb', '#f6a7b3', '#ab9990']
    start = 0
    for i, (name, share) in enumerate(shares):
        color = palette[i]
        width = 634 * share
        yield f'<rect x="{350+start:.2f}" y="397" width="{width:.2f}" height="20" fill="{color}"/>'
        start += width
        x, y = 350 + 334*(i//4), 456 + 35*(i%4)
        label = escape(name if len(name) <= 16 else name[:15]+'…')
        percent = escape(percentage(share))
        yield f'<rect x="{x}" y="{y-14}" width="13" height="13" fill="{color}"/>'
        yield f'<text x="{x+23}" y="{y}">{label}</text>'
        yield f'<text x="{x+300}" y="{y}" fill="{color}" text-anchor="end">{percent}</text>'


def snapshot(days, history, stats):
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
    for x, value in zip((30, 324, 548, 790), (total, week_total, current, best)):
        parts.append(f'<text x="{x}" y="83" class="score">{value:,}</text>')
    for y, value in zip((408, 483, 558), (stats.repos, stats.stars, stats.forks)):
        parts.append(f'<text x="272" y="{y}" class="count" text-anchor="end">{value:,}</text>')
    for i, (label, color) in enumerate(zip((0, *RANGES), COLORS)):
        x = 30 + 95*i
        parts.append(f'<rect x="{x}" y="305" width="14" height="14" fill="{color}"/>')
        parts.append(f'<text x="{x+21}" y="319">{label}{"+" if label else ""}</text>')
    for i, (day, count) in enumerate(days, offset):
        grid[i] = count
        week, row = divmod(i, 7)
        x = 31 + 18*week
        if day.day == 1 and week <= 50:
            parts.append(f'<text x="{x}" y="280">{day:%b}</text>')
        color = COLORS[bisect_right(RANGES, count)]
        parts.append(f'<rect x="{x}" y="{135+18*row}" width="15" height="15" fill="{color}"/>')
    parts.extend(language_chart(shares))
    parts.append(snake_style(grid))
    legend = ', '.join(f'{name} {percentage(share)}' for name, share in shares)
    alt = escape(f'{summary} {account} Languages by bytes, excluding forks. {legend}.')
    text = (
        '[<picture><source media="(prefers-reduced-motion: reduce)" srcset="assets/activity.svg#still">'
        f'<img src="assets/activity.svg" alt="{alt}" width="100%"></picture>]'
        '(https://github.com/Kaos599?tab=overview)\n\n'
        f'**{total:,} contributions** · {first:%d %b %Y} – {last:%d %b %Y} · **{week_total:,}** this week'
    )
    return '\n'.join(parts), text, grid


def refresh(root, calendar, pages, past, today):
    """Check all inputs and markers before changing any of the three files."""
    days, _ = parse_calendar(calendar)
    if days[-1][0] not in (today, today - timedelta(days=1)):
        raise ValueError('Stale calendar')
    stats = aggregate(pages)
    joined = date.fromisoformat(pages[0]['data']['user']['createdAt'][:10]).year
    history = combine(days, [parse_calendar(page)[0] for page in past], joined)
    svg, md, grid = snapshot(days, history, stats)
    game = '<script>const grid = ' + json.dumps(grid) + ';</script>'
    updates = {root/'assets/activity.svg': svg, root/'README.md': md, root/'snake.html': game}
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
    pages = json.loads(subprocess.check_output(
        ['gh', 'api', 'graphql', '--paginate', '--slurp', '-f', 'query='+QUERY], timeout=90))
    calendar = fetch_calendar()
    joined = date.fromisoformat(pages[0]['data']['user']['createdAt'][:10]).year
    end = parse_calendar(calendar)[0][-1][0].year
    past = [fetch_calendar(year) for year in range(joined, end)]
    refresh(ROOT, calendar, pages, past, datetime.now(timezone.utc).date())
