#!/usr/bin/env python3
"""Build the telemetry cards shown on the profile README.

Reads commits (default branch, every author except automation bots),
languages and pull requests from every repository the account owns (private ones included, given a token that can see them)
and writes themed SVG cards to assets/metrics/. Standard library only;
GitHub is reached through the `gh` CLI, which reads GH_TOKEN.

    GH_TOKEN=<token> python3 .github/scripts/build_metrics.py

Settings live in .github/metrics.config.json. METRICS_REPOS (a comma
separated list of repo names) overrides repository discovery, for runs
where the token cannot list the account's repositories.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((ROOT / ".github" / "metrics.config.json").read_text())
OUT = ROOT / CONFIG.get("output_dir", "assets/metrics")
USER = CONFIG["user"]
TZ = ZoneInfo(CONFIG.get("timezone", "UTC"))

# ── theme ────────────────────────────────────────────────────────────────
BG = "#0a0a0b"
EDGE = "#2a1218"
GRID = "#161013"
TEXT = "#e5e5e5"
MUTED = "#8c7b7f"
ACCENT = "#ff5466"
ACCENT2 = "#ff9b8e"
HEAT = ["#161013", "#4a0e25", "#7a1830", "#d1404a", "#ff5466"]
LANG_COLORS = ["#ff5466", "#ffb3a7", "#d1404a", "#f2d7da", "#a82550", "#ff9b8e", "#5c4a4e"]
FONT = "'Fira Code','JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"


# ── GitHub access ────────────────────────────────────────────────────────
def gh(path: str) -> object:
    res = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"gh api {path}: {res.stderr.strip() or res.stdout.strip()}")
    return json.loads(res.stdout or "null")


def gh_pages(path: str) -> list:
    sep = "&" if "?" in path else "?"
    items, page = [], 1
    while True:
        batch = gh(f"{path}{sep}per_page=100&page={page}")
        if not batch:
            return items
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


def is_bot(account: dict | None) -> bool:
    """Automation accounts (Dependabot, Actions...) don't count as work.

    Everything else on the default branch does: commits from this account,
    from linked alt accounts, and from coding agents run on the owner's behalf.
    """
    login = ((account or {}).get("login") or "").lower()
    skip = {a.lower() for a in CONFIG.get("exclude_authors", [])}
    return login in skip or (login.endswith("[bot]") and login not in {"claude[bot]"})


def discover_repos() -> list[dict]:
    exclude = {r.lower() for r in CONFIG.get("exclude", [])}
    names = [n.strip() for n in os.environ.get("METRICS_REPOS", "").split(",") if n.strip()]
    if names:
        repos = [gh(f"repos/{USER}/{n}") for n in names]
    else:
        repos = gh_pages("user/repos?affiliation=owner&sort=pushed")
    return [r for r in repos if not r.get("fork") and r["name"].lower() not in exclude]


def collect() -> dict:
    repos = discover_repos()
    print(f"{len(repos)} repositories", file=sys.stderr)
    languages: Counter = Counter()
    ignored = set(CONFIG.get("ignore_languages", []))
    commit_times: list[dt.datetime] = []
    per_repo: Counter = Counter()
    prs = merged = 0
    for repo in repos:
        full = repo["full_name"]
        for lang, size in (gh(f"repos/{full}/languages") or {}).items():
            if lang not in ignored:
                languages[lang] += size
        try:
            commits = [c for c in gh_pages(f"repos/{full}/commits") if not is_bot(c.get("author"))]
        except RuntimeError as err:  # an empty repository answers 409
            if "409" not in str(err):
                raise
            commits = []
        for c in commits:
            stamp = dt.datetime.fromisoformat(c["commit"]["author"]["date"].replace("Z", "+00:00"))
            commit_times.append(stamp.astimezone(TZ))
        per_repo[repo["name"]] = len(commits)
        for pr in gh_pages(f"repos/{full}/pulls?state=all"):
            if not is_bot(pr.get("user")):
                prs += 1
                merged += bool(pr.get("merged_at"))
        print(f"  {repo['name']}: {len(commits)} commits", file=sys.stderr)
    return {
        "repos": len(repos),
        "private": sum(1 for r in repos if r.get("private")),
        "languages": languages,
        "commits": sorted(commit_times),
        "per_repo": per_repo,
        "prs": prs,
        "merged": merged,
    }


# ── derived numbers ──────────────────────────────────────────────────────
def streaks(days: set[dt.date], today: dt.date) -> tuple[int, int]:
    longest = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and (d - prev).days == 1 else 1
        longest = max(longest, run)
        prev = d
    cur, d = 0, today if today in days else today - dt.timedelta(days=1)
    while d in days:
        cur += 1
        d -= dt.timedelta(days=1)
    return cur, longest


def summarize(raw: dict, today: dt.date) -> dict:
    commits = raw["commits"]
    by_day = Counter(c.date() for c in commits)
    current, longest = streaks(set(by_day), today)
    busiest = max(by_day.items(), key=lambda kv: (kv[1], kv[0])) if by_day else (today, 0)
    hours = Counter(c.hour for c in commits)
    weekdays = Counter(c.weekday() for c in commits)
    year_ago = today - dt.timedelta(days=364)
    total_bytes = sum(raw["languages"].values()) or 1
    langs = raw["languages"].most_common()
    top = [(name, size / total_bytes) for name, size in langs[:6]]
    rest = 1 - sum(share for _, share in top)
    if rest > 0.0005:
        top.append(("other", rest))
    return {
        "total_commits": len(commits),
        "repos": raw["repos"],
        "private": raw["private"],
        "prs": raw["prs"],
        "merged": raw["merged"],
        "active_days": len(by_day),
        "current_streak": current,
        "longest_streak": longest,
        "busiest_day": [busiest[0].isoformat(), busiest[1]],
        "first_commit": commits[0].date().isoformat() if commits else None,
        "year_commits": sum(n for d, n in by_day.items() if d >= year_ago),
        "languages": [[n, round(s, 4)] for n, s in top],
        "language_count": len(langs),
        "hours": [hours.get(h, 0) for h in range(24)],
        "weekdays": [weekdays.get(w, 0) for w in range(7)],
        "daily": {d.isoformat(): n for d, n in sorted(by_day.items()) if d >= year_ago},
        "per_repo": raw["per_repo"].most_common(),
    }


# ── SVG helpers ──────────────────────────────────────────────────────────
def fmt(n: int) -> str:
    return f"{n:,}"


def card(width: int, height: int, title: str, body: str, stamp: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">
<style>
  text {{ font-family: {FONT}; fill: {TEXT}; }}
  .muted {{ fill: {MUTED}; }} .accent {{ fill: {ACCENT}; }} .accent2 {{ fill: {ACCENT2}; }}
  .fade {{ opacity: 0; animation: fade .6s ease-out forwards; }}
  .grow {{ transform-box: fill-box; transform-origin: left center; transform: scaleX(0); animation: grow .9s cubic-bezier(.2,.8,.2,1) forwards; }}
  .rise {{ transform-box: fill-box; transform-origin: center bottom; transform: scaleY(0); animation: rise .8s cubic-bezier(.2,.8,.2,1) forwards; }}
  .blink {{ animation: blink 1.1s steps(1) infinite; }}
  @keyframes fade {{ to {{ opacity: 1; }} }}
  @keyframes grow {{ to {{ transform: scaleX(1); }} }}
  @keyframes rise {{ to {{ transform: scaleY(1); }} }}
  @keyframes blink {{ 50% {{ opacity: 0; }} }}
  @media (prefers-reduced-motion: reduce) {{
    .fade, .grow, .rise {{ animation: none; opacity: 1; transform: none; }} .blink {{ animation: none; }}
  }}
</style>
<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" fill="{BG}" stroke="{EDGE}"/>
<circle cx="20" cy="20" r="4" fill="{HEAT[2]}"/><circle cx="33" cy="20" r="4" fill="{HEAT[3]}"/><circle cx="46" cy="20" r="4" fill="{ACCENT}"/>
<text x="62" y="24" font-size="12" class="accent">{escape(title)}</text>
<text x="{width - 18}" y="24" font-size="10" class="muted" text-anchor="end">{escape(stamp)}</text>
<line x1="16" y1="36" x2="{width - 16}" y2="36" stroke="{EDGE}"/>
{body}
</svg>
"""


def overview_card(m: dict, stamp: str) -> str:
    since = dt.date.fromisoformat(m["first_commit"]).strftime("%b %Y").lower() if m["first_commit"] else "—"
    busy_day, busy_n = m["busiest_day"]
    busy = dt.date.fromisoformat(busy_day).strftime("%b %d").lower()
    stats = [
        ("repositories", f"{m['repos']} · " + ("all private" if m["private"] == m["repos"] else f"{m['private']} private")),
        ("active days", fmt(m["active_days"])),
        ("current streak", f"{m['current_streak']} days"),
        ("longest streak", f"{m['longest_streak']} days"),
        ("pull requests", f"{fmt(m['prs'])} · {fmt(m['merged'])} merged"),
        ("busiest day", f"{busy_n} · {busy}"),
    ]
    rows = []
    for i, (label, value) in enumerate(stats):
        col, row = i % 2, i // 2
        x, y = 24 + col * 196, 128 + row * 31
        delay = 0.25 + i * 0.07
        rows.append(
            f'<g class="fade" style="animation-delay:{delay:.2f}s">'
            f'<text x="{x}" y="{y}" font-size="10" class="muted">{label}</text>'
            f'<text x="{x}" y="{y + 15}" font-size="13">{escape(value)}</text></g>'
        )
    body = f"""
<text x="24" y="84" font-size="40" font-weight="700" class="accent fade">{fmt(m['total_commits'])}</text>
<text x="26" y="104" font-size="11" class="muted fade" style="animation-delay:.1s">commits shipped since {since} · {fmt(m['year_commits'])} in the last year</text>
{''.join(rows)}"""
    return card(420, 220, "~/telemetry :: overview", body, stamp)


def languages_card(m: dict, stamp: str) -> str:
    x0, width, y = 24, 372, 58
    parts, legend, x = [], [], x0
    for i, (name, share) in enumerate(m["languages"]):
        w = max(width * share, 2)
        color = LANG_COLORS[i % len(LANG_COLORS)]
        parts.append(f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="12" fill="{color}"/>')
        x += w
        col, row = i % 2, i // 2
        lx, ly = 24 + col * 196, 116 + row * 26
        legend.append(
            f'<g class="fade" style="animation-delay:{0.3 + i * 0.07:.2f}s">'
            f'<rect x="{lx}" y="{ly - 9}" width="10" height="10" rx="2" fill="{color}"/>'
            f'<text x="{lx + 18}" y="{ly}" font-size="12">{escape(name.lower())}</text>'
            f'<text x="{lx + 172}" y="{ly}" font-size="12" class="muted" text-anchor="end">{share * 100:.1f}%</text></g>'
        )
    body = f"""
<clipPath id="bar"><rect x="{x0}" y="{y}" width="{width}" height="12" rx="6"/></clipPath>
<g clip-path="url(#bar)"><g class="grow">{''.join(parts)}</g></g>
<text x="24" y="88" font-size="10" class="muted">by bytes of code · {m['repos']} repos · {m['language_count']} languages</text>
{''.join(legend)}"""
    return card(420, 220, "~/telemetry :: languages", body, stamp)


def activity_card(m: dict, today: dt.date, stamp: str) -> str:
    daily = {dt.date.fromisoformat(k): v for k, v in m["daily"].items()}
    start = today - dt.timedelta(days=364)
    start -= dt.timedelta(days=(start.weekday() + 1) % 7)  # back to Sunday
    counts = sorted(v for v in daily.values() if v)
    def level(n: int) -> int:
        if not n or not counts:
            return 0
        rank = sum(1 for c in counts if c <= n) / len(counts)
        return 1 + min(3, int(rank * 4 - 1e-9))
    cell, gap, x0, y0 = 11, 3, 52, 66
    cols, months, d, col = [], [], start, 0
    last_month = None
    while d <= today:
        cells = []
        for row in range(7):
            day = d + dt.timedelta(days=row)
            if day > today:
                break
            n = daily.get(day, 0)
            title = f"{n} commit{'s' if n != 1 else ''} · {day.isoformat()}"
            cells.append(
                f'<rect x="{x0 + col * (cell + gap)}" y="{y0 + row * (cell + gap)}" width="{cell}" height="{cell}" rx="2" fill="{HEAT[level(n)]}"><title>{title}</title></rect>'
            )
        # label a month at its first full week; skip a stub month at the left edge
        first = d if d.day <= 7 or (col == 0 and d.day <= 14) else None
        if first and first.month != last_month and col < 51:
            months.append(f'<text x="{x0 + col * (cell + gap)}" y="{y0 - 8}" font-size="10" class="muted">{first.strftime("%b").lower()}</text>')
            last_month = first.month
        cols.append(f'<g class="fade" style="animation-delay:{col * 0.012:.3f}s">{"".join(cells)}</g>')
        d += dt.timedelta(days=7)
        col += 1
    days = "".join(
        f'<text x="{x0 - 10}" y="{y0 + r * (cell + gap) + 9}" font-size="9" class="muted" text-anchor="end">{lbl}</text>'
        for r, lbl in ((1, "mon"), (3, "wed"), (5, "fri"))
    )
    lx = 840 - 24 - 5 * (cell + gap) - 34
    legend = "".join(
        f'<rect x="{lx + i * (cell + gap)}" y="176" width="{cell}" height="{cell}" rx="2" fill="{c}"/>' for i, c in enumerate(HEAT)
    )
    active = sum(1 for v in daily.values() if v)
    body = f"""
{''.join(months)}{days}{''.join(cols)}
<text x="{x0}" y="186" font-size="11"><tspan class="accent">{fmt(m['year_commits'])}</tspan><tspan class="muted"> commits · {active} active days in the last year</tspan></text>
<text x="{lx - 8}" y="186" font-size="10" class="muted" text-anchor="end">less</text>{legend}
<text x="{lx + 5 * (cell + gap) + 4}" y="186" font-size="10" class="muted">more</text>"""
    return card(840, 204, "~/telemetry :: contribution topology", body, stamp)


def rhythm_card(m: dict, stamp: str) -> str:
    hours = m["hours"]
    peak = max(hours) or 1
    total = sum(hours) or 1
    peak_hour = hours.index(max(hours))
    night = sum(hours[h] for h in (*range(20, 24), *range(0, 5))) / total
    if peak_hour >= 20 or peak_hour < 5:
        kind = "night owl"
    elif peak_hour < 11:
        kind = "early bird"
    else:
        kind = "daylight builder"
    x0, base, bw, gap, hmax = 24, 168, 12, 3.5, 96
    bars = []
    for h, n in enumerate(hours):
        bh = max(hmax * n / peak, 2 if n else 1)
        fill = ACCENT if h == peak_hour else (HEAT[3] if (h >= 20 or h < 5) else HEAT[2])
        x = x0 + h * (bw + gap)
        bars.append(
            f'<rect class="rise" style="animation-delay:{h * 0.025:.3f}s" x="{x:.1f}" y="{base - bh:.1f}" width="{bw}" height="{bh:.1f}" rx="2" fill="{fill}"><title>{h:02d}:00 · {n} commits</title></rect>'
        )
    ticks = "".join(
        f'<text x="{x0 + h * (bw + gap) + bw / 2:.1f}" y="{base + 16}" font-size="9" class="muted" text-anchor="middle">{h:02d}</text>'
        for h in (0, 6, 12, 18, 23)
    )
    body = f"""
<text x="24" y="58" font-size="11" class="muted">commit hours · {escape(str(TZ))}</text>
<line x1="{x0}" y1="{base + 0.5}" x2="{x0 + 24 * (bw + gap) - gap}" y2="{base + 0.5}" stroke="{EDGE}"/>
{''.join(bars)}{ticks}
<text x="24" y="206" font-size="12"><tspan class="muted">chronotype </tspan><tspan class="accent">{kind}</tspan><tspan class="muted"> · peak {peak_hour:02d}:00 · {night * 100:.0f}% after dark</tspan><tspan class="accent blink"> _</tspan></text>"""
    return card(420, 224, "~/telemetry :: rhythm", body, stamp)


def repos_card(m: dict, stamp: str) -> str:
    top = m["per_repo"][:8]
    peak = top[0][1] if top and top[0][1] else 1
    rows = []
    for i, (name, n) in enumerate(top):
        y = 56 + i * 18
        w = max(184 * n / peak, 2)
        rows.append(
            f'<text x="24" y="{y + 9}" font-size="11">{escape(name[:18])}</text>'
            f'<rect x="164" y="{y}" width="184" height="10" rx="5" fill="{GRID}"/>'
            f'<rect class="grow" style="animation-delay:{i * 0.06:.2f}s" x="164" y="{y}" width="{w:.1f}" height="10" rx="5" fill="{ACCENT if i == 0 else HEAT[3]}"/>'
            f'<text x="396" y="{y + 9}" font-size="11" class="muted" text-anchor="end">{fmt(n)}</text>'
        )
    rest = m["per_repo"][8:]
    tail = f"+ {len(rest)} more repos · {fmt(sum(n for _, n in rest))} commits" if rest else ""
    body = f"""{''.join(rows)}
<text x="24" y="{56 + len(top) * 18 + 12}" font-size="10" class="muted">{tail}</text>"""
    return card(420, 224, "~/telemetry :: commit ledger", body, stamp)


# ── main ─────────────────────────────────────────────────────────────────
def main() -> None:
    today = dt.datetime.now(TZ).date()
    metrics = summarize(collect(), today)
    fingerprint = hashlib.sha256(json.dumps(metrics, sort_keys=True, default=str).encode()).hexdigest()
    data_file = OUT / "data.json"
    if data_file.exists() and json.loads(data_file.read_text()).get("fingerprint") == fingerprint:
        print("numbers unchanged; cards left as they are", file=sys.stderr)
        return
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = f"updated {today.isoformat()}"
    cards = {
        "overview.svg": overview_card(metrics, stamp),
        "languages.svg": languages_card(metrics, stamp),
        "activity.svg": activity_card(metrics, today, stamp),
        "rhythm.svg": rhythm_card(metrics, stamp),
        "repos.svg": repos_card(metrics, stamp),
    }
    for name, svg in cards.items():
        (OUT / name).write_text(svg)
    public = {k: v for k, v in metrics.items() if k != "daily"}
    data_file.write_text(json.dumps({"fingerprint": fingerprint, "updated": today.isoformat(), **public}, indent=2) + "\n")
    print(f"wrote {len(cards)} cards to {OUT.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    main()
