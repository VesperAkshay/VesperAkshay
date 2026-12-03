#!/usr/bin/env python3
"""Generate a pixel-art GitHub profile README (SVG assets + README.md).

Run locally:   GITHUB_TOKEN=ghp_xxx python scripts/generate.py
Run in CI:     see .github/workflows/update.yml (runs daily)

Without a token the script still works (public REST + contribution page),
but falls back to the values in FALLBACK for anything it cannot fetch.
"""
import base64
import hashlib
import html
import io
import json
import os
import re
import textwrap
import urllib.request
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

# ----------------------------------------------------------------- config
USER = os.environ.get("GH_USER", "VesperAkshay")
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

NAME = None      # e.g. "Akshay Patel"; None -> GitHub profile name
TAGLINE = None   # e.g. "Rust developer. Working on sqlite-rs right now."; None -> GitHub bio
CAPTION = "The monitor scrolls my latest commits; the shelf holds a book for each language I write."
PROJECT_COUNT = 4
EMPTY_DESCRIPTION = "A project in progress."

# Used only when a value cannot be fetched (rate limit, offline, no token).
FALLBACK = {
    "name": "Akshay Patel",
    "bio": "Rust developer. Working on sqlite-rs right now.",
    "followers": 23,
    "repo_count": 47,
    "stars": 52,
    "commits": 252,
    "pull_requests": 1,
    "projects": [
        {"name": "qr-code-generator", "description": None, "language": "JavaScript", "stargazers_count": 40},
        {"name": "dropwire", "language": "HTML", "stargazers_count": 3,
         "description": "Fast, zero-cloud, peer-to-peer encrypted file transfer engine written in Rust."},
        {"name": "Linkedin-Post-Multi-agent", "description": None, "language": "Python", "stargazers_count": 2},
        {"name": "File_Compression", "description": None, "language": "Python", "stargazers_count": 2},
    ],
    "commit_lines": [
        "sqlite-rs: Release v0.4.0: borrowed index reads",
        "sqlite-rs: Milestone N4.4: WAL checkpointing",
        "sqlite-rs: Milestone N4.3: WAL pager integration",
        "sqlite-rs: Milestone N4.2: SQLite file format",
        "Cropstudio: Initial commit: CropStudio",
        "proof: feat(auth): personalize home page",
    ],
}

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"
FONT_FILE = Path(__file__).resolve().parent / "fonts" / "vt323.woff2"

# ----------------------------------------------------------------- palette
GREEN = "#3fd068"
CARD = "#131a24"
CARD_LINE = "#232d3a"
TEXT = "#f1f5f9"
MUTED = "#8c97a6"
SOFT = "#aab4c1"

LANG_COLORS = {
    "Rust": "#dea584", "Python": "#4a8fd0", "JavaScript": "#f1e05a",
    "TypeScript": "#3b82d6", "HTML": "#e34c26", "CSS": "#8a63d2",
    "Go": "#00add8", "C": "#9aa3ad", "C++": "#f34b7d", "Java": "#d08a2a",
    "Shell": "#89e051", "Ruby": "#cc342d", "Kotlin": "#a97bff",
    "Swift": "#f05138", "Dart": "#00b4ab", "PHP": "#8892bf",
    "Jupyter Notebook": "#f37726", "Vue": "#41b883", "Lua": "#4d5fd0",
}
LANG_SHORT = {
    "JavaScript": "JS", "TypeScript": "TS", "Python": "PY", "Rust": "RS",
    "HTML": "H5", "CSS": "CS", "Jupyter Notebook": "NB", "Shell": "SH",
}
DEFAULT_LANG_COLOR = "#7d8590"
LEVEL_COLORS = ["#171d27", "#0e4429", "#006d32", "#26a641", "#3ddc5e"]


# ----------------------------------------------------------------- helpers
def esc(s):
    return html.escape(str(s), quote=False)


def hex_rgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def mix(c1, c2, t):
    """Blend c1 toward c2 by t (0 -> c1, 1 -> c2)."""
    a, b = hex_rgb(c1), hex_rgb(c2)
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def lang_color(lang):
    return LANG_COLORS.get(lang, DEFAULT_LANG_COLOR)


def ink_on(c):
    """Near-black or near-white text, whichever reads better on colour c."""
    r, g, b = hex_rgb(c)
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
    return "#10141a" if lum > 0.55 else "#f8fafc"


def http(url, data=None, accept=None, binary=False):
    headers = {"User-Agent": "pixel-readme-generator"}
    if accept:
        headers["Accept"] = accept
    if TOKEN and url.startswith("https://api.github.com"):
        headers["Authorization"] = f"Bearer {TOKEN}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(url, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read()
        return body if binary else body.decode("utf-8", "replace")
    except Exception as e:  # network, rate limit, 404 ...
        print(f"  ! could not fetch {url.split('?')[0]} ({e})")
        return None


def api(path):
    body = http("https://api.github.com" + path, accept="application/vnd.github+json")
    return json.loads(body) if body else None


# ----------------------------------------------------------------- data
def fetch_repos():
    repos = []
    for page in (1, 2, 3):
        chunk = api(f"/users/{USER}/repos?per_page=100&type=owner&sort=pushed&page={page}")
        if not chunk:
            break
        repos += chunk
        if len(chunk) < 100:
            break
    return repos


def fetch_recent_commits(repos):
    """Latest commit subjects by the user, newest first: 'repo: subject'."""
    # skip the profile repo itself so the monitor shows project commits, not README refreshes
    own = [r for r in repos if not r["fork"] and r["name"].lower() != USER.lower()][:5]
    found = []
    for r in own:
        items = api(f"/repos/{USER}/{r['name']}/commits?per_page=4&author={USER}") or []
        for c in items:
            msg = c["commit"]["message"].splitlines()[0].strip()
            when = c["commit"]["author"]["date"]
            found.append((when, f"{r['name']}: {msg}"))
    found.sort(reverse=True)
    return [line for _, line in found[:8]]


def fetch_contribution_totals():
    if not TOKEN:
        return None
    q = """query($login:String!){user(login:$login){contributionsCollection{
             totalCommitContributions totalPullRequestContributions}}}"""
    body = http("https://api.github.com/graphql",
                data=json.dumps({"query": q, "variables": {"login": USER}}).encode())
    try:
        c = json.loads(body)["data"]["user"]["contributionsCollection"]
        return c["totalCommitContributions"], c["totalPullRequestContributions"]
    except Exception:
        return None


def fetch_calendar():
    """Scrape the public contribution calendar -> list of (date, count, level)."""
    page = http(f"https://github.com/users/{USER}/contributions")
    if not page:
        return []
    tips = {m.group(1): m.group(2)
            for m in re.finditer(r'for="(contribution-day-component-[^"]+)"[^>]*>([^<]*)<', page)}
    days = []
    for tag in re.finditer(r'<td\b([^>]*ContributionCalendar-day[^>]*)>', page):
        a = tag.group(1)
        d = re.search(r'data-date="([^"]+)"', a)
        lv = re.search(r'data-level="(\d)"', a)
        i = re.search(r'\bid="([^"]+)"', a)
        if not (d and lv and i):
            continue
        m = re.match(r"\s*(\d+)\s+contribution", tips.get(i.group(1), ""))
        days.append((date.fromisoformat(d.group(1)), int(m.group(1)) if m else 0, int(lv.group(1))))
    days.sort()
    return days


def streaks(days):
    counts = {d: c for d, c, _ in days}
    best = run = 0
    for d, c, _ in days:
        run = run + 1 if c > 0 else 0
        best = max(best, run)
    cur, d = 0, date.today()
    if counts.get(d, 0) == 0:
        d -= timedelta(days=1)
    while counts.get(d, 0) > 0:
        cur += 1
        d -= timedelta(days=1)
    return cur, best


def load_data():
    print("Fetching data for", USER)
    user = api(f"/users/{USER}") or {}
    repos = fetch_repos()
    owned = [r for r in repos if not r["fork"]]

    langs = Counter(r["language"] for r in owned if r["language"])
    featured = [r for r in owned
                if r["name"].lower() not in (USER.lower(), f"{USER.lower()}.github.io")]
    featured.sort(key=lambda r: (r["stargazers_count"], r["pushed_at"] or ""), reverse=True)
    for p in FALLBACK["projects"]:
        p.setdefault("html_url", f"https://github.com/{USER}/{p['name']}")

    totals = fetch_contribution_totals()
    calendar = fetch_calendar()
    cur, best = streaks(calendar) if calendar else (5, 15)

    commit_lines = fetch_recent_commits(repos) if repos else []
    return {
        "name": NAME or user.get("name") or FALLBACK["name"],
        "bio": TAGLINE or user.get("bio") or FALLBACK["bio"],
        "followers": user.get("followers", FALLBACK["followers"]),
        "repo_count": len(owned) if repos else FALLBACK["repo_count"],
        "stars": sum(r["stargazers_count"] for r in owned) if repos else FALLBACK["stars"],
        "commits": totals[0] if totals else FALLBACK["commits"],
        "pull_requests": totals[1] if totals else FALLBACK["pull_requests"],
        "languages": [l for l, _ in langs.most_common(5)] or ["Rust", "Python", "TypeScript", "JavaScript", "HTML"],
        "projects": (featured or FALLBACK["projects"])[:PROJECT_COUNT],
        "commit_lines": commit_lines or FALLBACK["commit_lines"],
        "calendar": calendar,
        "year_total": sum(c for _, c, _ in calendar) if calendar else 348,
        "current_streak": cur,
        "best_streak": best,
    }


# ----------------------------------------------------------------- svg bits
def font_css():
    face = ""
    if FONT_FILE.exists():
        b64 = base64.b64encode(FONT_FILE.read_bytes()).decode()
        face = f"@font-face{{font-family:'VT323';src:url(data:font/woff2;base64,{b64}) format('woff2');}}"
    return (face +
            ".px{font-family:'VT323','Courier New',monospace}"
            ".sans{font-family:'Segoe UI',-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif}"
            ".mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,'Courier New',monospace}")


def svg(w, h, body, extra_css="", title=""):
    t = f"<title>{esc(title)}</title>" if title else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img">{t}<style>{font_css()}{extra_css}</style>{body}</svg>\n')


def pixel_cells(seed, cols=9, rows=9):
    """Symmetric 'identicon' cells: list of (x, y, strength) with strength 1 or 2."""
    h = hashlib.sha256(seed.encode()).digest()
    half = (cols + 1) // 2
    cells = []
    for y in range(rows):
        for x in range(half):
            v = h[(y * half + x) % len(h)]
            s = 0 if v < 95 else (1 if v < 175 else 2)
            if s:
                cells.append((x, y, s))
                if cols - 1 - x != x:
                    cells.append((cols - 1 - x, y, s))
    return cells


def avatar_cells(size=32):
    """Pixelate the GitHub avatar into <=size x size cells grouped as runs."""
    try:
        from PIL import Image
    except ImportError:
        return None
    raw = None
    local = ROOT / "avatar.png"
    if local.exists():
        raw = local.read_bytes()
    else:
        raw = http(f"https://github.com/{USER}.png?size=256", binary=True)
    if not raw:
        return None
    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB").resize((size, size), Image.BILINEAR)
        img = img.quantize(colors=28, method=Image.MEDIANCUT).convert("RGB")
        return [[img.getpixel((x, y)) for x in range(size)] for y in range(size)]
    except Exception as e:
        print("  ! avatar processing failed:", e)
        return None


# ----------------------------------------------------------------- hero
def make_hero(d):
    S = 8
    parts = []

    def R(x, y, w, h, c, o=None):
        op = f' opacity="{o}"' if o else ""
        parts.append(f'<rect x="{x * S}" y="{y * S}" width="{w * S}" height="{h * S}" fill="{c}"{op}/>')

    def disc(cx, cy, r, c):
        for y in range(int(cy - r) - 1, int(cy + r) + 2):
            for x in range(int(cx - r) - 1, int(cx + r) + 2):
                if (x + .5 - cx) ** 2 + (y + .5 - cy) ** 2 <= r * r:
                    R(x, y, 1, 1, c)

    # wall with soft vertical stripes
    R(0, 0, 120, 48, "#192040")
    for x in range(0, 120, 8):
        R(x, 0, 4, 48, "#1d2646")
    # floor + planks
    R(0, 47, 120, 1, "#6b4a30")
    R(0, 48, 120, 12, "#3a281d")
    for y in (51, 55, 59):
        R(0, y, 120, 1, "#2d1e16")
    for row, (y0, off) in enumerate(((48, 10), (52, 30), (56, 4))):
        for x in range(off, 120, 36):
            R(x, y0, 1, 3, "#2d1e16")

    # window
    R(4, 6, 29, 23, "#0b0d12")
    for (x, y) in ((5, 7), (19, 7), (5, 18), (19, 18)):
        R(x, y, 13, 10, "#6cb4ff")
    R(24, 10, 5, 4, "#f4c542")
    R(25, 9, 3, 1, "#f4c542")
    R(21, 10, 5, 2, "#ffffff")
    R(22, 9, 3, 1, "#ffffff")
    R(3, 29, 31, 2, "#6b4a30")
    R(3, 31, 31, 1, "#4d3421")

    # plant
    R(22, 33, 2, 1, "#2f9d4c")
    R(22, 34, 1, 8, "#2a8a42")
    R(18, 35, 4, 2, "#2f9d4c")
    R(23, 35, 4, 2, "#2f9d4c")
    R(18, 38, 4, 2, "#2f9d4c")
    R(23, 38, 4, 2, "#2f9d4c")
    R(19, 42, 8, 2, "#b9643f")
    R(20, 44, 6, 4, "#a0543a")

    # lamp: light cone, pole, shade
    parts.append(f'<polygon points="{38 * S},{21 * S} {44.5 * S},{21 * S} {50 * S},{35.5 * S} {34 * S},{35.5 * S}" '
                 f'fill="#2a2e3a" opacity=".85"/>')
    R(40, 21, 1, 15, "#3b4150")
    R(38, 18, 6, 3, "#f2c84b")

    # desk
    R(38, 39, 2, 9, "#6b4a30")
    R(82, 39, 2, 9, "#6b4a30")
    R(36, 36, 50, 3, "#7c5232")
    R(36, 36, 50, 1, "#8b5e3a")
    R(36, 39, 50, 1, "#5a3a22")

    # monitor
    R(45, 15, 33, 19, "#3a4252")
    R(46, 16, 31, 17, "#0b1a33")
    R(58, 34, 3, 1, "#1f2430")
    R(53, 35, 12, 1, "#2a3040")

    # mug
    R(74, 31, 4, 5, "#e8dfd0")
    R(78, 32, 1, 3, "#e8dfd0")

    # chair
    R(68, 32, 2, 8, "#2a3140")
    R(60, 40, 10, 2, "#2a3140")
    R(64, 42, 2, 5, "#2a3140")
    R(61, 47, 8, 1, "#2a3140")

    # clock
    disc(104, 9, 4.6, "#12151c")
    disc(104, 9, 3.8, "#f3e8d4")
    R(104, 6, 1, 3, "#12151c")
    R(104, 9, 3, 1, "#12151c")

    # shelves with one book per language
    R(93, 24, 24, 2, "#6b4a30")
    R(93, 26, 24, 1, "#4d3421")
    R(93, 33, 24, 2, "#6b4a30")
    R(93, 35, 24, 1, "#4d3421")
    langs = d["languages"][:5]
    # give the longest names the widest/tallest books so their spines stay readable
    by_length = sorted(range(len(langs)), key=lambda i: len(langs[i]), reverse=True)
    widths = dict(zip(by_length, (5, 5, 4, 3, 2)))
    heights = dict(zip(by_length, (7, 7, 7, 6, 5)))
    x = 94
    for i, lang in enumerate(langs):
        c = lang_color(lang)
        w, h = widths[i], heights[i]
        R(x, 24 - h, w, h, c)
        R(x, 24 - h + 1, w, 1, mix(c, "#000000", .35))
        R(x, 22, w, 1, mix(c, "#000000", .25))

        # language name up the spine, sized to fit the book
        fs = min(8.0, (h * S - 10) / (len(lang) * 0.58))
        cx, cy = (x + w / 2) * S, (24 - h / 2) * S
        parts.append(f'<text transform="translate({cx:.1f},{cy:.1f}) rotate(-90)" '
                     f'text-anchor="middle" class="sans" font-size="{fs:.1f}" '
                     f'font-weight="700" fill="{ink_on(c)}">{esc(lang)}</text>')
        x += w + 1

    # cat
    R(92, 46, 3, 1, "#e8963c")
    R(95, 45, 8, 3, "#e8963c")
    R(97, 46, 4, 1, "#c9742a")
    R(102, 44, 4, 4, "#e8963c")
    R(102, 43, 1, 1, "#e8963c")
    R(105, 43, 1, 1, "#e8963c")
    R(104, 45, 2, 1, "#7a3b10")

    scene = "".join(parts)

    # sign with name (uppercase pixel font)
    name = d["name"].upper()
    size = min(52, int(318 / (max(len(name), 1) * 0.5)))
    sign = (f'<rect x="{37 * S}" y="{5 * S}" width="{43 * S}" height="{8 * S}" fill="#14110f"/>'
            f'<rect x="{38 * S}" y="{6 * S}" width="{41 * S}" height="{6 * S}" fill="#f3e8d4"/>'
            f'<text x="{58.5 * S}" y="{9 * S + size * 0.28}" text-anchor="middle" class="px" '
            f'font-size="{size}" letter-spacing="3" fill="#15110d">{esc(name)}</text>')

    # monitor text: static prompt + scrolling commit list
    LH = 19
    # keep every line inside the 248px screen instead of clipping mid-word
    lines = [(l if len(l) <= 34 else l[:33].rstrip() + "…") for l in d["commit_lines"]][:8]
    n = len(lines)
    rows = "".join(
        f'<text x="{376}" y="{172 + i * LH}" class="mono" font-size="11" fill="#4ade80">{esc(l)}</text>'
        for i, l in enumerate(lines + lines))
    screen = (f'<clipPath id="scr"><rect x="{368}" y="{156}" width="{248}" height="{106}"/></clipPath>'
              f'<text x="376" y="148" class="mono" font-size="11" fill="#d6deeb">$ git log --oneline</text>'
              f'<g clip-path="url(#scr)"><g class="scroll">{rows}</g></g>')
    z = f'<text x="{110 * S}" y="{37 * S}" class="px zz" font-size="40" fill="#8892a6">Z</text>'

    css = (f"@keyframes scroll{{from{{transform:translateY(0)}}to{{transform:translateY(-{n * LH}px)}}}}"
           f".scroll{{animation:scroll {max(n, 1) * 2.4:.1f}s linear infinite;will-change:transform}}"
           "@keyframes zz{0%,100%{opacity:.15}50%{opacity:.8}}.zz{animation:zz 3.2s ease-in-out infinite}"
           "@media (prefers-reduced-motion:reduce){.scroll,.zz{animation:none}}")
    body = ('<clipPath id="round"><rect width="960" height="480" rx="18"/></clipPath>'
            f'<g clip-path="url(#round)" shape-rendering="crispEdges">{scene}</g>'
            f'<g clip-path="url(#round)">{sign}{screen}{z}</g>')
    return svg(960, 480, body, css, f"{d['name']}'s pixel-art desk")


# ----------------------------------------------------------------- about + stats
def make_about(d):
    out = []
    out.append(f'<rect x=".5" y=".5" width="959" height="239" rx="16" fill="{CARD}" stroke="{CARD_LINE}"/>')
    out.append(f'<text x="36" y="62" class="px" font-size="30" fill="{GREEN}" letter-spacing="1">&gt; ABOUT</text>')
    out.append(f'<text x="36" y="112" class="sans" font-size="33" font-weight="800" fill="#ffffff">{esc(d["name"])}</text>')
    out.append(f'<text x="36" y="150" class="sans" font-size="19" fill="#dde4ee">{esc(d["bio"])}</text>')
    meta = f'{d["followers"]} followers · {d["repo_count"]} repositories · ★ {d["stars"]} stars'
    out.append(f'<text x="36" y="203" class="mono" font-size="13" fill="{MUTED}">{esc(meta)}</text>')

    # avatar frame
    ax, ay, box = 790, 50, 140
    out.append(f'<rect x="{ax}" y="{ay}" width="{box}" height="{box}" fill="#0b0f14" stroke="#f1f5f9" stroke-width="3"/>')
    pad, inner = 6, box - 12
    grid = avatar_cells(32)
    out.append('<g shape-rendering="crispEdges">')
    if grid:
        n = len(grid)
        cell = inner / n
        for y, row in enumerate(grid):
            x = 0
            while x < n:
                x2 = x
                while x2 + 1 < n and row[x2 + 1] == row[x]:
                    x2 += 1
                r, g, b = row[x]
                out.append(f'<rect x="{ax + pad + x * cell:.2f}" y="{ay + pad + y * cell:.2f}" '
                           f'width="{(x2 - x + 1) * cell + .3:.2f}" height="{cell + .3:.2f}" fill="rgb({r},{g},{b})"/>')
                x = x2 + 1
    else:  # no avatar available: identicon placeholder
        cells = pixel_cells(USER, 12, 12)
        cell = inner / 12
        out.append(f'<rect x="{ax + pad}" y="{ay + pad}" width="{inner}" height="{inner}" fill="#1c2a22"/>')
        for x, y, s in cells:
            out.append(f'<rect x="{ax + pad + x * cell:.2f}" y="{ay + pad + y * cell:.2f}" width="{cell:.2f}" '
                       f'height="{cell:.2f}" fill="{GREEN if s == 2 else mix(GREEN, "#1c2a22", .5)}"/>')
    out.append("</g>")

    # stats strip
    sy = 256
    out.append(f'<rect x=".5" y="{sy + .5}" width="959" height="95" rx="14" fill="{CARD}" stroke="{CARD_LINE}"/>')
    stats = [(d["commits"], "COMMITS"), (d["pull_requests"], "PULL REQS"),
             (d["stars"], "STARS"), (f'{d["best_streak"]}D', "BEST STREAK")]
    for (val, label), x in zip(stats, (30, 270, 500, 730)):
        out.append(f'<text x="{x}" y="{sy + 52}" class="px" font-size="56" fill="#ffffff">{esc(val)}</text>')
        out.append(f'<text x="{x}" y="{sy + 82}" class="px" font-size="24" fill="{MUTED}" letter-spacing="2">{label}</text>')
    return svg(960, 352, "".join(out), title=f"About {d['name']}")


# ----------------------------------------------------------------- projects
def make_projects_heading():
    body = (f'<text x="4" y="42" class="px" font-size="42" fill="{GREEN}" letter-spacing="2">&gt; PROJECTS</text>'
            f'<line x1="250" y1="30" x2="960" y2="30" stroke="#2c3b33" stroke-width="1.5" stroke-dasharray="5 5"/>')
    return svg(960, 56, body, title="Projects")


def make_project_card(repo):
    lang = repo.get("language")
    color = lang_color(lang)
    W, H = 470, 184
    out = [f'<rect x=".5" y=".5" width="{W - 1}" height="{H - 1}" rx="14" fill="{CARD}" stroke="{CARD_LINE}"/>']

    # generated pixel icon in the language colour
    ix, iy, box = 16, 37, 110
    out.append(f'<rect x="{ix}" y="{iy}" width="{box}" height="{box}" rx="10" fill="{mix(color, "#11161d", .72)}"/>')
    cells = pixel_cells(repo["name"], 9, 9)
    cell = 10
    ox, oy = ix + (box - 9 * cell) // 2, iy + (box - 9 * cell) // 2
    out.append('<g shape-rendering="crispEdges">')
    for x, y, s in cells:
        c = color if s == 2 else mix(color, "#11161d", .45)
        out.append(f'<rect x="{ox + x * cell}" y="{oy + y * cell}" width="{cell}" height="{cell}" fill="{c}"/>')
    out.append("</g>")

    tx = 146
    out.append(f'<text x="{tx}" y="48" class="mono" font-size="15" font-weight="700" fill="#ffffff">{esc(repo["name"][:28])}</text>')
    desc = repo.get("description") or EMPTY_DESCRIPTION
    for i, line in enumerate(textwrap.wrap(desc, 30)[:3]):
        out.append(f'<text x="{tx}" y="{78 + i * 22}" class="sans" font-size="15" fill="{SOFT}">{esc(line)}</text>')

    out.append(f'<text x="{tx}" y="{H - 20}" class="px" font-size="30" fill="{GREEN}">★ {repo["stargazers_count"]}</text>')
    if lang:
        short = LANG_SHORT.get(lang, lang[:2].upper())
        label_x = W - 22
        out.append(f'<text x="{label_x}" y="{H - 22}" text-anchor="end" class="mono" font-size="13" fill="{MUTED}">{esc(lang)}</text>')
        bx = label_x - (len(lang) * 7.9) - 30
        out.append(f'<rect x="{bx:.1f}" y="{H - 37}" width="20" height="20" rx="4" fill="{color}"/>')
        out.append(f'<text x="{bx + 10:.1f}" y="{H - 22.5}" text-anchor="middle" class="mono" font-size="10" '
                   f'font-weight="800" fill="#10141a">{esc(short)}</text>')
    return svg(W, H, "".join(out), title=repo["name"])


# ----------------------------------------------------------------- activity
def make_activity(d):
    W, H = 960, 292
    out = [f'<rect x=".5" y=".5" width="{W - 1}" height="{H - 1}" rx="18" fill="{CARD}" stroke="{CARD_LINE}"/>',
           f'<text x="36" y="56" class="px" font-size="30" fill="{GREEN}" letter-spacing="1">&gt; ACTIVITY</text>']
    cal = d["calendar"]
    gx, gy, cell, pitch, cols = 40, 92, 14, 19, 25
    out.append('<g shape-rendering="crispEdges">')
    if cal:
        first = cal[0][0]
        first_row = (first.weekday() + 1) % 7  # Sunday = 0
        cells = {}
        for dt, _, lv in cal:
            idx = (dt - first).days + first_row
            cells[(idx // 7, idx % 7)] = lv
        last_col = max(c for c, _ in cells)
        for (c, r), lv in cells.items():
            col = c - (last_col - cols + 1)
            if 0 <= col < cols:
                out.append(f'<rect x="{gx + col * pitch}" y="{gy + r * pitch}" width="{cell}" height="{cell}" '
                           f'rx="1" fill="{LEVEL_COLORS[lv]}"/>')
    out.append("</g>")

    def stat(y, label, value):
        out.append(f'<text x="620" y="{y}" class="mono" font-size="11" fill="{MUTED}" letter-spacing="2">{label}</text>')
        out.append(f'<text x="620" y="{y + 29}" class="sans" font-size="25" font-weight="800" fill="#ffffff">{value}</text>')

    unit = lambda n: f"{n} day" + ("" if n == 1 else "s")
    stat(104, "CURRENT STREAK", unit(d["current_streak"]))
    stat(168, "BEST STREAK", unit(d["best_streak"]))
    stat(232, "THIS YEAR", d["year_total"])
    return svg(W, H, "".join(out), title="Contribution activity")


# ----------------------------------------------------------------- readme
def make_readme(d):
    cells = []
    for i, repo in enumerate(d["projects"], 1):
        cells.append(f'<td width="50%"><a href="{repo["html_url"]}">'
                     f'<img src="assets/project-{i}.svg" alt="{esc(repo["name"])}" width="100%"></a></td>')
    rows = ""
    for i in range(0, len(cells), 2):
        rows += "<tr>" + "".join(cells[i:i + 2]) + "</tr>\n"
    return f"""<p align="center">
  <img src="assets/hero.svg" alt="Pixel-art desk with {esc(d['name'])}'s name above a monitor scrolling git commits" width="100%">
</p>

{CAPTION}

[GitHub](https://github.com/{USER})

<img src="assets/about.svg" alt="About {esc(d['name'])}" width="100%">

<img src="assets/projects-heading.svg" alt="Projects" width="100%">

<table>
{rows}</table>

<img src="assets/activity.svg" alt="Contribution activity and streaks" width="100%">

Pixel Studio · refreshed daily with GitHub Actions
"""


def main():
    d = load_data()
    OUT.mkdir(exist_ok=True)
    (OUT / "hero.svg").write_text(make_hero(d), encoding="utf-8")
    (OUT / "about.svg").write_text(make_about(d), encoding="utf-8")
    (OUT / "projects-heading.svg").write_text(make_projects_heading(), encoding="utf-8")
    for old in OUT.glob("project-*.svg"):
        old.unlink()
    for i, repo in enumerate(d["projects"], 1):
        (OUT / f"project-{i}.svg").write_text(make_project_card(repo), encoding="utf-8")
    (OUT / "activity.svg").write_text(make_activity(d), encoding="utf-8")
    (ROOT / "README.md").write_text(make_readme(d), encoding="utf-8")
    print(f"Done: {d['commits']} commits, {d['pull_requests']} PRs, {d['stars']} stars, "
          f"streak {d['current_streak']}/{d['best_streak']}, year {d['year_total']}")
    print("Projects:", ", ".join(f"{r['name']} ({r['stargazers_count']}★)" for r in d["projects"]))


if __name__ == "__main__":
    main()
