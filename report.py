#!/usr/bin/env python3
"""The one page a coach reads: a self-contained HTML report per session.

Written next to the CSVs. No internet, no fonts to fetch, no JavaScript: a
single file that opens on any laptop in Dahab whether or not the wifi is up.

Every number carries one line saying what it is and a trust label, because the
report gets shown to the person who was filmed. A figure without its label is a
figure somebody will quote back at you.

The numbers themselves are never calculated here. They come from the same
Attempt objects that write attempts.csv and draw the overlay, so the three can
never disagree.
"""

from __future__ import annotations

import html
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------------------
# What every number means. Keep in step with docs/metrics.md; if a figure is
# not in that file it does not belong in this report.
# ---------------------------------------------------------------------------

TRUST_TESTED = "tested"
TRUST_INDICATION = "indication"
TRUST_UNTESTED = "not tested"

TRUST_BLURB = {
    TRUST_TESTED: "checked against a human count on real footage, within the "
                  "stated margin",
    TRUST_INDICATION: "calculated from tested events, so good for comparing "
                      "against last month or against the group, not as an "
                      "absolute figure",
    TRUST_UNTESTED: "nobody has checked this against a count yet, so read it "
                    "as a hint at most",
}


def stroke_trust(discipline: str, kind: str = "PULL") -> str:
    """How far a stroke count can be trusted, per discipline and per kind.

    **Bifin pulls are tested.** Six counted windows, four divers, two camera
    setups, every one inside the bar.

    **Bifin kicks are an indication.** Five of the six windows are inside the
    bar after the detector was rebuilt on 29-11, against one of six before.
    Leave-one-out, fitting on five windows and measuring on the sixth, puts
    two of six inside, so it is not yet shown to work on footage it was not
    fitted to.

    **DNF is an indication at best, for both.** Three counted windows, and all
    three are the same diver in one clip. The kick detector gets all three
    inside the bar and holds up under leave-one-out, which is encouraging and
    is still one diver. The pull count misses one of the three.

    Anything else has never been counted at all.
    """
    if discipline not in ("bifins", "dnf"):
        return TRUST_UNTESTED
    if discipline == "dnf":
        return TRUST_INDICATION
    return TRUST_INDICATION if kind == "KICK" else TRUST_TESTED


METRICS = {
    "duration": ("Duration",
                 "Last stroke minus first stroke, so the push-off and the glide "
                 "into the wall are not in it.", TRUST_INDICATION),
    "pulls": ("Pulls", "Hands travelling from a reach to the hips, along the "
                       "body axis.", None),
    "kicks": ("Kicks", "In a fin discipline, each swing of the difference "
                       "between the two legs. In no-fins, each time both legs "
                       "draw in together. The rhythm comes from the footage "
                       "itself, not from a setting.",
              None),
    "turns": ("Turns", "The body axis rotating more than 110 degrees and "
                       "staying turned, with a stroke after it.",
              TRUST_UNTESTED),
    "pulls_per_min": ("Pulls per minute", "Pulls over the length of the "
                      "attempt. Never added to the kicks: they are different "
                      "movements.", None),
    "kicks_per_min": ("Kicks per minute", "Kicks over the length of the "
                      "attempt.", None),
    "kick_rhythm": ("Kick rhythm", "The median time between two kicks, with "
                    "the middle half of the intervals as the spread. In a "
                    "continuous discipline this is what a gap between strokes "
                    "actually measures.", TRUST_INDICATION),
    "glide_total": ("Glide", "Every gap between strokes longer than 0.8 s, "
                    "added up. Move that threshold and this number moves with "
                    "it.", TRUST_INDICATION),
    "glide_share": ("Glide share", "Glide time over the length of the attempt. "
                    "Within a phase, a glide that crosses the boundary counts "
                    "only for the part inside.", TRUST_INDICATION),
    "longest_glide": ("Longest glide", "The single largest gap between two "
                      "strokes.", TRUST_INDICATION),
    "phases": ("Start, middle and end",
               "The same counts over the first 20%, middle 60% and last 20% of "
               "the attempt. A finish burst lasts ten to fifteen seconds, so an "
               "even third would average it away.", TRUST_INDICATION),
    "finish_ratio": ("Finish ratio", "The rate over the last fifth divided by "
                     "the rate over the first fifth. Above 1.15 reads as a "
                     "wind-up, below 0.85 as a fade.", TRUST_INDICATION),
    "laps": ("Laps", "The attempt split at each turn.", TRUST_UNTESTED),
}

EVENT_ROWS = (("PULL", "Pulls", "--series-1"),
              ("KICK", "Kicks", "--series-2"),
              ("TURN", "Turns", "--series-3"))

# Palette from the house data-viz reference, validated for all pairs in both
# modes (worst CVD delta E 9.2 light / 9.4 dark). Light aqua sits under 3:1 on
# the light surface, so every row carries a visible text label and every figure
# also appears in a table: colour never carries meaning on its own here.
STYLE = """
:root {
  color-scheme: light;
  --surface-1: #fcfcfb; --page: #f9f9f7;
  --text-primary: #0b0b0b; --text-secondary: #52514e; --muted: #898781;
  --grid: #e1e0d9; --axis: #c3c2b7; --border: rgba(11,11,11,0.10);
  --series-1: #2a78d6; --series-2: #eb6834; --series-3: #1baf7a;
  --good: #0ca30c; --warning: #fab219; --critical: #d03b3b;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --surface-1: #1a1a19; --page: #0d0d0d;
    --text-primary: #f0efec; --text-secondary: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --axis: #383835; --border: rgba(255,255,255,0.10);
    --series-1: #3987e5; --series-2: #d95926; --series-3: #199e70;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface-1: #1a1a19; --page: #0d0d0d;
  --text-primary: #f0efec; --text-secondary: #c3c2b7; --muted: #898781;
  --grid: #2c2c2a; --axis: #383835; --border: rgba(255,255,255,0.10);
  --series-1: #3987e5; --series-2: #d95926; --series-3: #199e70;
}
* { box-sizing: border-box; }
body {
  margin: 0; padding: 24px 16px 64px;
  background: var(--page); color: var(--text-primary);
  font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
.wrap { max-width: 920px; margin: 0 auto; }
h1 { font-size: 24px; margin: 0 0 4px; letter-spacing: -0.01em; }
h2 { font-size: 18px; margin: 0 0 2px; letter-spacing: -0.01em; }
h3 { font-size: 14px; margin: 24px 0 8px; color: var(--text-secondary);
     text-transform: uppercase; letter-spacing: 0.06em; font-weight: 600; }
.sub { color: var(--text-secondary); margin: 0 0 24px; }
.card {
  background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 10px; padding: 20px; margin: 0 0 20px;
}
.tiles { display: flex; flex-wrap: wrap; gap: 10px; margin: 4px 0 0; }
.tile {
  flex: 1 1 150px; min-width: 150px;
  border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px;
}
.tile .v { font-size: 26px; font-weight: 650; letter-spacing: -0.02em;
           line-height: 1.1; }
.tile .k { font-size: 13px; color: var(--text-secondary); margin-top: 2px; }
.tile .e { font-size: 12px; color: var(--muted); margin-top: 6px; }
.trust {
  display: inline-block; font-size: 11px; line-height: 1.5; padding: 0 6px;
  border-radius: 999px; border: 1px solid var(--border);
  color: var(--text-secondary); margin-top: 8px; white-space: nowrap;
}
.trust.tested { border-color: var(--good); color: var(--good); }
.trust.untested { border-color: var(--critical); color: var(--critical); }
table { border-collapse: collapse; width: 100%; font-size: 14px;
        margin-top: 6px; }
th, td { text-align: right; padding: 7px 8px;
         border-bottom: 1px solid var(--grid); }
th:first-child, td:first-child { text-align: left; }
th { color: var(--text-secondary); font-weight: 600; font-size: 12px;
     text-transform: uppercase; letter-spacing: 0.05em; }
tbody tr:last-child td { border-bottom: none; }
.note { font-size: 13px; color: var(--text-secondary); margin: 10px 0 0; }
.legend { display: flex; flex-wrap: wrap; gap: 14px; margin: 10px 0 0;
          font-size: 13px; color: var(--text-secondary); }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.swatch { width: 11px; height: 11px; border-radius: 3px; display: inline-block; }
.q { display: flex; gap: 10px; align-items: flex-start; margin: 0 0 8px; }
.q:last-child { margin-bottom: 0; }
.q .icon { flex: none; font-weight: 700; width: 18px; text-align: center; }
.q.ok .icon { color: var(--good); }
.q.warn .icon { color: var(--warning); }
svg { display: block; width: 100%; height: auto; }
.foot { font-size: 13px; color: var(--text-secondary); margin-top: 32px;
        border-top: 1px solid var(--border); padding-top: 16px; }
.foot dt { font-weight: 650; color: var(--text-primary); margin-top: 10px; }
.foot dd { margin: 2px 0 0; }
@media (max-width: 560px) {
  .tile { flex: 1 1 100%; }
  table { font-size: 13px; }
  th, td { padding: 6px 4px; }
}
"""


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _trust_pill(trust: str) -> str:
    css = {TRUST_TESTED: "tested", TRUST_INDICATION: "indication",
           TRUST_UNTESTED: "untested"}[trust]
    return f'<div class="trust {css}">{_esc(trust)}</div>'


def _tile(value: str, key: str, trust: str) -> str:
    label, explain, _ = METRICS[key]
    return (f'<div class="tile"><div class="v">{_esc(value)}</div>'
            f'<div class="k">{_esc(label)}</div>'
            f'<div class="e">{_esc(explain)}</div>'
            f'{_trust_pill(trust)}</div>')


# ---------------------------------------------------------------------------
# The timeline
# ---------------------------------------------------------------------------

def _timeline_svg(attempt, config) -> str:
    """One row per event kind, over the length of the attempt.

    Identity is carried by the row and its text label as much as by colour, so
    the chart still reads in greyscale and for a colour-blind viewer.
    """
    width, left, right = 880.0, 74.0, 16.0
    row_h, top = 30.0, 26.0
    rows = len(EVENT_ROWS)
    height = top + rows * row_h + 34.0
    span = max(attempt.duration_s, 1e-6)
    plot_w = width - left - right

    def x_of(t: float) -> float:
        return left + plot_w * (t - attempt.start_s) / span

    parts = [f'<svg viewBox="0 0 {width:.0f} {height:.0f}" role="img" '
             f'aria-label="Timeline of attempt {attempt.index}">']

    # Phase bands behind everything, so start / middle / end is visible here
    # and not only in the table below it.
    for number, phase in enumerate(attempt.phases()):
        x0, x1 = x_of(phase.start_s), x_of(phase.end_s)
        if number % 2 == 0:
            parts.append(f'<rect x="{x0:.1f}" y="{top - 8:.1f}" '
                         f'width="{max(0.0, x1 - x0):.1f}" '
                         f'height="{rows * row_h + 8:.1f}" '
                         f'fill="var(--grid)" opacity="0.5"/>')
        parts.append(f'<text x="{(x0 + x1) / 2:.1f}" y="{top - 13:.1f}" '
                     f'text-anchor="middle" font-size="11" '
                     f'fill="var(--muted)">{_esc(phase.label)}</text>')

    # Glide bands, only where the discipline has glides to show.
    if attempt.shows_glide:
        for a, b in attempt.glide_intervals:
            parts.append(
                f'<rect x="{x_of(a):.1f}" y="{top - 8:.1f}" '
                f'width="{max(1.0, x_of(b) - x_of(a)):.1f}" '
                f'height="{rows * row_h + 8:.1f}" fill="var(--series-3)" '
                f'opacity="0.13"><title>glide {b - a:.1f}s</title></rect>')

    base_y = top + rows * row_h
    for number, (kind, label, colour) in enumerate(EVENT_ROWS):
        y = top + number * row_h + row_h / 2
        parts.append(f'<text x="{left - 10:.1f}" y="{y + 4:.1f}" '
                     f'text-anchor="end" font-size="12" '
                     f'fill="var(--text-secondary)">{_esc(label)}</text>')
        parts.append(f'<line x1="{left:.1f}" y1="{y:.1f}" x2="{width - right:.1f}" '
                     f'y2="{y:.1f}" stroke="var(--grid)" stroke-width="1"/>')
        for event in attempt.events:
            if event.kind != kind:
                continue
            x = x_of(event.time_s)
            mark_h = 18.0 if kind == "TURN" else 13.0
            parts.append(
                f'<rect x="{x - 1.6:.1f}" y="{y - mark_h / 2:.1f}" width="3.2" '
                f'height="{mark_h:.1f}" rx="1.6" fill="var({colour})">'
                f'<title>{_esc(label[:-1])} at '
                f'{event.time_s - attempt.start_s:.1f}s into the attempt '
                f'(confidence {event.confidence:.2f})</title></rect>')

    # Time axis, ticks every 10 s of attempt time.
    parts.append(f'<line x1="{left:.1f}" y1="{base_y:.1f}" '
                 f'x2="{width - right:.1f}" y2="{base_y:.1f}" '
                 f'stroke="var(--axis)" stroke-width="1"/>')
    step = 10.0 if span <= 120 else 30.0
    tick = 0.0
    while tick <= span + 0.01:
        x = x_of(attempt.start_s + tick)
        parts.append(f'<line x1="{x:.1f}" y1="{base_y:.1f}" x2="{x:.1f}" '
                     f'y2="{base_y + 4:.1f}" stroke="var(--axis)"/>')
        parts.append(f'<text x="{x:.1f}" y="{base_y + 18:.1f}" '
                     f'text-anchor="middle" font-size="11" '
                     f'fill="var(--muted)">{tick:.0f}s</text>')
        tick += step
    parts.append('</svg>')
    return "".join(parts)


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

def _quality_block(problems: list[str]) -> str:
    if not problems:
        return ('<div class="q ok"><div class="icon">&#10003;</div><div>'
                'Steady camera, consistent tracking, attempts long enough. '
                'Nothing here argues against reading the numbers as they '
                'stand.</div></div>')
    rows = "".join(f'<div class="q warn"><div class="icon">!</div>'
                   f'<div>{_esc(p)}</div></div>' for p in problems)
    return rows + ('<p class="note">The numbers below are still shown. Read '
                   'them as indicative, and fix the filming rather than the '
                   'thresholds.</p>')


def _attempt_section(attempt, config) -> str:
    trust = stroke_trust(attempt.discipline)
    glides = attempt.glides
    kick_intervals = attempt.intervals("KICK")

    kick_trust = stroke_trust(attempt.discipline, "KICK")
    tiles = [
        _tile(f"{attempt.duration_s:.1f}s", "duration", TRUST_INDICATION),
        _tile(str(attempt.count("PULL")), "pulls", trust),
        _tile(str(attempt.count("KICK")), "kicks", kick_trust),
        _tile(str(attempt.count("TURN")), "turns", TRUST_UNTESTED),
    ]
    rates = [
        _tile(f"{attempt.per_minute('PULL'):.1f}", "pulls_per_min", trust),
        _tile(f"{attempt.per_minute('KICK'):.1f}", "kicks_per_min", kick_trust),
    ]
    if len(kick_intervals):
        rates.append(_tile(
            f"{np.median(kick_intervals):.2f}s "
            f"({np.percentile(kick_intervals, 25):.2f}-"
            f"{np.percentile(kick_intervals, 75):.2f})",
            "kick_rhythm", TRUST_INDICATION))
    if attempt.shows_glide:
        rates.append(_tile(
            f"{attempt.glide_total_s:.1f}s ({attempt.glide_share * 100:.0f}%)",
            "glide_total", TRUST_INDICATION))
        if len(glides):
            rates.append(_tile(f"{glides.max():.1f}s", "longest_glide",
                               TRUST_INDICATION))

    legend = "".join(
        f'<span><i class="swatch" style="background:var({c})"></i>{_esc(l)}</span>'
        for _, l, c in EVENT_ROWS)
    if attempt.shows_glide:
        legend += ('<span><i class="swatch" style="background:var(--series-3);'
                   'opacity:0.3"></i>glide</span>')

    # Phase table. Every figure in the timeline above is also here as a
    # number, which is what makes the chart safe to read without colour.
    head = ["Phase", "Window", "Pulls", "P / min", "Kicks", "K / min"]
    if attempt.shows_glide:
        head += ["Glide", "Glide %"]
    body = []
    for phase in attempt.phases():
        cells = [phase.label,
                 f"{phase.start_s - attempt.start_s:.0f}-"
                 f"{phase.end_s - attempt.start_s:.0f}s",
                 str(phase.count("PULL")), f"{phase.per_minute('PULL'):.1f}",
                 str(phase.count("KICK")), f"{phase.per_minute('KICK'):.1f}"]
        if attempt.shows_glide:
            cells += [f"{phase.glide_total_s:.1f}s",
                      f"{phase.glide_share * 100:.0f}%"]
        body.append("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in cells)
                    + "</tr>")
    table = ('<table><thead><tr>'
             + "".join(f"<th>{_esc(h)}</th>" for h in head)
             + '</tr></thead><tbody>' + "".join(body) + '</tbody></table>')

    kind = attempt.main_stroke
    ratio = attempt.finish_ratio(kind)
    if ratio is None:
        finish = (f'<p class="note">Finish ratio: too few {kind.lower()}s in '
                  f'the first fifth to divide by.</p>')
    else:
        if ratio >= 1.15:
            verdict = "finishes faster than it starts"
        elif ratio <= 0.85:
            verdict = "finishes slower than it starts"
        else:
            verdict = "starts and finishes at the same rate"
        extra = ""
        peak = attempt.peak_phase(kind)
        if peak != "end":
            extra = (f" The fastest phase was the {peak}, so this is not a "
                     f"finish burst.")
        finish = (f'<p class="note"><strong>{_esc(kind.lower())}s finish ratio '
                  f'{ratio:.2f}</strong>: {_esc(verdict)}.{_esc(extra)} '
                  f'{_esc(METRICS["finish_ratio"][1])}</p>')

    laps = ""
    turns_in = [e for e in attempt.events if e.kind == "TURN"]
    if turns_in:
        bounds = ([attempt.start_s] + [t.time_s for t in turns_in]
                  + [attempt.end_s])
        rows = []
        for number in range(len(bounds) - 1):
            start, end = bounds[number], bounds[number + 1]
            inside = [e for e in attempt.strokes if start <= e.time_s < end]
            rows.append(
                f"<tr><td>Lap {number + 1}</td><td>{end - start:.1f}s</td>"
                f"<td>{sum(1 for e in inside if e.kind == 'PULL')}</td>"
                f"<td>{sum(1 for e in inside if e.kind == 'KICK')}</td></tr>")
        laps = ('<h3>Laps</h3><table><thead><tr><th>Lap</th><th>Time</th>'
                '<th>Pulls</th><th>Kicks</th></tr></thead><tbody>'
                + "".join(rows) + '</tbody></table>'
                + f'<p class="note">{_esc(METRICS["laps"][1])} '
                  f'Turn detection is <strong>not tested</strong> against a '
                  f'human count, so a lap count can be wrong.</p>')

    glide_note = ""
    if attempt.discipline == "unknown":
        glide_note = ('<p class="note">No glide figure is shown. Without a '
                      'discipline the tool cannot tell a glide from a kick '
                      'rhythm, and a figure that could be either is one it '
                      'cannot defend. Run it again with <code>--discipline'
                      '</code> to get one.</p>')
    elif not attempt.shows_glide:
        glide_note = (f'<p class="note">No glide figure is shown for '
                      f'{_esc(attempt.discipline)}: in a continuous kick a gap '
                      f'between strokes is the rhythm, not a glide. The kick '
                      f'rhythm above is what that gap actually measures.</p>')

    return (f'<section class="card">'
            f'<h2>Attempt {attempt.index}</h2>'
            f'<p class="sub">{attempt.start_s:.1f}s to {attempt.end_s:.1f}s '
            f'in the clip &middot; {_esc(attempt.discipline)}</p>'
            f'<div class="tiles">{"".join(tiles)}</div>'
            f'<h3>Timeline</h3>{_timeline_svg(attempt, config)}'
            f'<div class="legend">{legend}</div>'
            f'<h3>Rates</h3><div class="tiles">{"".join(rates)}</div>'
            f'{glide_note}'
            f'<h3>Start, middle and end</h3>{table}'
            f'<p class="note">{_esc(METRICS["phases"][1])}</p>'
            f'{finish}'
            f'{laps}'
            f'</section>')


def build_report(session: str, video_name: str, track, attempts,
                 problems: list[str], discipline: str,
                 session_date: str | None = None, config=None) -> str:
    """The whole page as one string. Nothing here recalculates a number."""
    clip_s = track.n_frames / track.fps if track.fps else 0.0
    when = f" &middot; {_esc(session_date)}" if session_date else ""

    if attempts:
        body = "".join(_attempt_section(a, config) for a in attempts)
    else:
        body = ('<section class="card"><h2>No attempt found</h2>'
                '<p class="note">An attempt needs at least four strokes with '
                'no gap longer than eight seconds. Either nothing was swum, or '
                'the strokes were not detected. Watch the overlay before '
                'blaming the swimmer.</p></section>')

    trust_rows = "".join(
        f"<dt>{_esc(name)}</dt><dd>{_esc(text)}</dd>"
        for name, text in TRUST_BLURB.items())

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(session)} &middot; freedive pose report</title>
<style>{STYLE}</style></head>
<body><div class="wrap">
<h1>{_esc(session)}</h1>
<p class="sub">{_esc(video_name)} &middot; {clip_s:.0f}s of footage &middot;
{_esc(discipline)}{when}</p>

<section class="card">
<h2>Can these numbers be trusted?</h2>
<p class="sub">Checked before anything else, because a clip that fails here
gives numbers that look exact and mean little.</p>
{_quality_block(problems)}
</section>

{body}

<div class="foot">
<p><strong>How far to trust a number.</strong> Every figure on this page carries
one of three labels.</p>
<dl>{trust_rows}</dl>
<p><strong>Bifins.</strong> Six windows counted by hand across four divers.
Pulls are within one on every window. Kicks are within one on five of six
after the detector was rebuilt on 29-11, but fitting on five windows and
measuring on the sixth only puts two of six inside the bar, so kicks stay an
indication. Kicks per minute and the kick rhythm inherit that.</p>
<p><strong>No-fins.</strong> Three windows, and all three are the same diver
in one clip. Kicks land inside the bar on all three and hold up when each is
held out of the fitting, which is encouraging and is still one person. Pulls
miss on one of the three. Everything here is an indication.</p>
<p><strong>Monofin has never been counted at all</strong>, so every figure in
that discipline is a hint rather than a measurement.</p>
<p>Everything was calculated on this machine. No footage was uploaded
anywhere.</p>
</div>
</div></body></html>
"""


def write_report(path: Path, **kwargs) -> Path:
    path.write_text(build_report(**kwargs))
    try:
        shown = path.relative_to(Path.cwd())
    except ValueError:
        shown = path
    print(f"  wrote {shown}")
    return path
