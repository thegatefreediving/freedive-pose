#!/usr/bin/env python3
"""Run the analysis over a folder of videos and build a baseline from it.

A baseline answers "what is normal here": the spread of stroke rate, glide
share and finish ratio across many attempts. That is what makes one diver's
number mean something, because 75% glide only reads as high or low against the
rest of the group.

READ THIS BEFORE TRUSTING A BASELINE
------------------------------------
A baseline of an uncalibrated detector is a precise measurement of its bias. If
the kick detector fires twice per cycle, running a hundred videos through it
produces a confident and wrong norm, and every athlete is then compared against
it. The count test in the README is not optional groundwork for this, it is the
thing that makes the numbers below mean anything in absolute terms.

What a baseline IS good for before calibration: relative comparison. A
consistent bias largely cancels when you ask whether one diver is above or
below the group, or whether they improved between March and June. Use it for
that, and hold off on absolute claims until the counting is done.

Usage:
    python batch.py videos/                       # everything in a folder
    python batch.py videos/ --discipline dnf      # label the discipline
    python batch.py videos/ --overlays            # also render each overlay
"""

from __future__ import annotations

import argparse
import csv
import sys
import traceback
from pathlib import Path

import numpy as np

import analyse

VIDEO_SUFFIXES = {".mp4", ".mov", ".avi", ".m4v", ".mkv"}

BASELINE_COLUMNS = [
    "source", "discipline", "attempt", "duration_s",
    "pulls", "kicks", "turns", "strokes",
    "pulls_per_min", "kicks_per_min", "kick_interval_median_s",
    "glide_total_s", "glide_share", "longest_glide_s",
    "pull_finish_ratio", "kick_finish_ratio",
    "start_kicks_per_min", "middle_kicks_per_min", "end_kicks_per_min",
    "detection_rate", "camera_rotation_deg", "axis_flip_share", "usable",
]

# An attempt only joins the baseline if the footage was good enough to believe.
# Poor clips are still written out, flagged, so you can see what was excluded.
USABLE_MIN_DETECTION = 0.80
USABLE_MAX_CAMERA_ROTATION = 90.0
USABLE_MAX_FLIP_SHARE = 0.10
USABLE_MIN_DURATION_S = 15.0

# Which columns the distribution is reported over, and how to label them.
BASELINE_METRICS = [
    ("duration_s", "attempt length (s)"),
    ("pulls_per_min", "pulls per minute"),
    ("kicks_per_min", "kicks per minute"),
    ("kick_interval_median_s", "seconds between kicks"),
    ("glide_share", "glide share"),
    ("longest_glide_s", "longest glide (s)"),
    ("kick_finish_ratio", "kick finish ratio"),
]


def find_videos(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    return sorted(p for p in target.rglob("*")
                  if p.suffix.lower() in VIDEO_SUFFIXES and p.is_file())


def load_existing(path: Path) -> tuple[list[dict], set[str]]:
    """Rows already in the baseline, so a rerun picks up where it stopped."""
    if not path.exists():
        return [], set()
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    return rows, {row["source"] for row in rows}


def analyse_one(video: Path, discipline: str,
                overlays: bool, out_dir: Path) -> list[dict]:
    track = analyse.extract_track(video)
    if track.n_frames == 0:
        raise RuntimeError("no frames")

    if track.detection_rate < analyse.MIN_DETECTION_RATE:
        # Below the step-0 gate the landmarks are not worth running events on,
        # so record the clip as unusable rather than inventing strokes for it.
        return [{
            "source": video.name, "discipline": discipline, "attempt": 0,
            "duration_s": f"{track.n_frames / track.fps:.3f}",
            "detection_rate": f"{track.detection_rate:.4f}",
            "camera_rotation_deg": f"{float(np.ptp(track.camera_angle)):.1f}",
            "axis_flip_share": "", "usable": "no",
            **{c: "" for c in BASELINE_COLUMNS
               if c not in ("source", "discipline", "attempt", "duration_s",
                            "detection_rate", "camera_rotation_deg",
                            "axis_flip_share", "usable")},
        }]

    signals = analyse.compute_signals(track)
    events = analyse.detect_events(track, signals, discipline)
    attempts = analyse.segment_attempts(events, discipline)
    analyse.verify_shares(attempts)

    if overlays:
        out_dir.mkdir(parents=True, exist_ok=True)
        analyse.render_overlay(video, out_dir / f"{video.stem}-overlay.mp4",
                               track, events, attempts)

    swing = float(np.ptp(track.camera_angle))
    flip_share = signals.axis_flips / max(1, track.n_frames)
    rows: list[dict] = []
    for attempt in attempts:
        glides = attempt.glides
        kick_intervals = attempt.intervals("KICK")
        phases = {p.label: p for p in attempt.phases()}
        minutes = attempt.duration_s / 60.0 if attempt.duration_s > 0 else 0.0
        usable = (track.detection_rate >= USABLE_MIN_DETECTION
                  and swing <= USABLE_MAX_CAMERA_ROTATION
                  and flip_share <= USABLE_MAX_FLIP_SHARE
                  and attempt.duration_s >= USABLE_MIN_DURATION_S)
        rows.append({
            "source": video.name,
            "discipline": discipline,
            "attempt": attempt.index,
            "duration_s": f"{attempt.duration_s:.3f}",
            "pulls": attempt.count("PULL"),
            "kicks": attempt.count("KICK"),
            "turns": attempt.count("TURN"),
            "strokes": len(attempt.strokes),
            "pulls_per_min": f"{attempt.count('PULL') / minutes:.2f}" if minutes else "",
            "kicks_per_min": f"{attempt.count('KICK') / minutes:.2f}" if minutes else "",
            "kick_interval_median_s": (f"{np.median(kick_intervals):.3f}"
                                       if len(kick_intervals) else ""),
            "glide_total_s": (f"{attempt.glide_total_s:.3f}"
                              if attempt.shows_glide else ""),
            "glide_share": (f"{attempt.glide_share:.4f}"
                            if attempt.shows_glide else ""),
            "longest_glide_s": (f"{glides.max():.3f}"
                                if attempt.shows_glide and len(glides) else ""),
            "pull_finish_ratio": analyse._ratio_cell(attempt.finish_ratio("PULL")),
            "kick_finish_ratio": analyse._ratio_cell(attempt.finish_ratio("KICK")),
            **{f"{label}_kicks_per_min": f"{phases[label].per_minute('KICK'):.2f}"
               for label in ("start", "middle", "end")},
            "detection_rate": f"{track.detection_rate:.4f}",
            "camera_rotation_deg": f"{swing:.1f}",
            "axis_flip_share": f"{flip_share:.4f}",
            "usable": "yes" if usable else "no",
        })

    if not rows:
        rows.append({
            "source": video.name, "discipline": discipline, "attempt": 0,
            "duration_s": f"{track.n_frames / track.fps:.3f}",
            "detection_rate": f"{track.detection_rate:.4f}",
            "camera_rotation_deg": f"{swing:.1f}",
            "axis_flip_share": f"{flip_share:.4f}", "usable": "no",
            **{c: "" for c in BASELINE_COLUMNS
               if c not in ("source", "discipline", "attempt", "duration_s",
                            "detection_rate", "camera_rotation_deg",
                            "axis_flip_share", "usable")},
        })
    return rows


def _number(row: dict, column: str) -> float | None:
    value = row.get(column)
    if value in (None, ""):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _exclusion_reasons(row: dict) -> list[str]:
    """Why this row is not in the baseline. Plain enough to act on."""
    reasons: list[str] = []
    detection = _number(row, "detection_rate")
    if detection is not None and detection < USABLE_MIN_DETECTION:
        reasons.append(f"tracking under {USABLE_MIN_DETECTION:.0%} "
                       f"(film overhead, calm water, dark suit)")
    swing = _number(row, "camera_rotation_deg")
    if swing is not None and swing > USABLE_MAX_CAMERA_ROTATION:
        reasons.append(f"camera moved over {USABLE_MAX_CAMERA_ROTATION:.0f} deg "
                       f"(rest the phone on something)")
    flips = _number(row, "axis_flip_share")
    if flips is not None and flips > USABLE_MAX_FLIP_SHARE:
        reasons.append(f"head and feet swapped over {USABLE_MAX_FLIP_SHARE:.0%} "
                       f"of frames (film at a slight angle)")
    duration = _number(row, "duration_s")
    if row.get("attempt") in ("0", 0):
        reasons.append("no attempt detected (nothing swum, or strokes missed)")
    elif duration is not None and duration < USABLE_MIN_DURATION_S:
        reasons.append(f"attempt under {USABLE_MIN_DURATION_S:.0f}s "
                       f"(too short to read phases off)")
    return reasons or ["excluded, reason not recorded"]


def print_baseline(rows: list[dict]) -> None:
    """The distribution, per discipline, over the attempts worth believing."""
    usable = [r for r in rows if r.get("usable") == "yes"]
    print()
    print("=" * 72)
    print("BASELINE")
    print("=" * 72)
    print(f"  {len(rows)} rows, {len(usable)} usable "
          f"({len(rows) - len(usable)} excluded on footage quality)")

    excluded = [r for r in rows if r.get("usable") != "yes"]
    if excluded:
        reasons: dict[str, list[str]] = {}
        for row in excluded:
            for reason in _exclusion_reasons(row):
                reasons.setdefault(reason, []).append(row["source"])
        print()
        print("  why clips were excluded (a clip can fail more than one):")
        for reason, sources in sorted(reasons.items(),
                                      key=lambda item: -len(item[1])):
            names = ", ".join(sorted(set(sources))[:3])
            more = len(set(sources)) - 3
            print(f"    {len(set(sources)):3d}  {reason}")
            print(f"         {names}" + (f" and {more} more" if more > 0 else ""))

    if not usable:
        print()
        print("  Nothing usable yet. A clip qualifies with detection over "
              f"{USABLE_MIN_DETECTION:.0%},")
        print(f"  camera rotation under {USABLE_MAX_CAMERA_ROTATION:.0f} deg, "
              f"axis flips under {USABLE_MAX_FLIP_SHARE:.0%},")
        print(f"  and an attempt of at least {USABLE_MIN_DURATION_S:.0f}s.")
        print("=" * 72)
        return

    for discipline in sorted({r["discipline"] for r in usable}):
        group = [r for r in usable if r["discipline"] == discipline]
        print()
        print(f"  {discipline}  ({len(group)} attempts from "
              f"{len({r['source'] for r in group})} clips)")
        if len(group) < 10:
            print("    Fewer than 10 attempts. Treat this as a first look, "
                  "not a norm.")
        print(f"    {'metric':<24} {'p25':>8} {'median':>8} {'p75':>8} "
              f"{'min':>8} {'max':>8}")
        for column, label in BASELINE_METRICS:
            values = np.array([float(r[column]) for r in group
                               if r.get(column) not in (None, "")])
            if not len(values):
                continue
            p25, median, p75 = np.percentile(values, [25, 50, 75])
            print(f"    {label:<24} {p25:8.2f} {median:8.2f} {p75:8.2f} "
                  f"{values.min():8.2f} {values.max():8.2f}")
    print()
    print("  Reminder: these are this detector's numbers, not ground truth.")
    print("  Until the count test is done, compare divers against each other")
    print("  and against themselves over time, not against the absolute values.")
    print("=" * 72)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the analysis over many videos and build a baseline.")
    parser.add_argument("target", type=Path,
                        help="a folder of videos, or a single video")
    parser.add_argument("--baseline", type=Path,
                        default=Path("output/baseline.csv"),
                        help="where the combined table lives "
                             "(default: output/baseline.csv)")
    parser.add_argument("--discipline", default="unknown",
                        choices=list(analyse.DISCIPLINES)
                                + list(analyse.DISCIPLINE_ALIASES),
                        metavar="{dnf,bifins,monofin,unknown}",
                        help="discipline for this batch. Baselines do not "
                             "carry across disciplines")
    parser.add_argument("--overlays", action="store_true",
                        help="also render an overlay per video. Slow, and "
                             "usually not what you want for a hundred clips")
    parser.add_argument("--out-dir", type=Path, default=Path("output"),
                        help="where overlays go, if any")
    parser.add_argument("--redo", action="store_true",
                        help="reanalyse videos already in the baseline")
    args = parser.parse_args()

    args.discipline = analyse.DISCIPLINE_ALIASES.get(args.discipline,
                                                     args.discipline)

    if not args.target.exists():
        sys.exit(f"No such path: {args.target}")

    videos = find_videos(args.target)
    if not videos:
        sys.exit(f"No videos found in {args.target}")

    args.baseline.parent.mkdir(parents=True, exist_ok=True)
    rows, done = load_existing(args.baseline)
    if args.redo:
        rows, done = [], set()

    todo = [v for v in videos if v.name not in done]
    print(f"{len(videos)} video(s) found, {len(todo)} to analyse, "
          f"{len(videos) - len(todo)} already in the baseline.")
    if args.overlays and not analyse.find_ffmpeg():
        print("WARNING: ffmpeg missing, overlays fall back to OpenCV's encoder.")

    failures: list[tuple[str, str]] = []
    for number, video in enumerate(todo, start=1):
        print()
        print(f"[{number}/{len(todo)}] {video.name}")
        try:
            rows.extend(analyse_one(video, args.discipline, args.overlays,
                                    args.out_dir))
        except KeyboardInterrupt:
            print("\nInterrupted. Writing what is done so far.")
            break
        except Exception as error:  # one bad file must not lose the batch
            failures.append((video.name, str(error)))
            print(f"  FAILED: {error}")
            traceback.print_exc(limit=1)
        # Written after every video, so an overnight run that dies still leaves
        # everything it managed.
        write_baseline(args.baseline, rows)

    write_baseline(args.baseline, rows)
    if failures:
        print()
        print(f"{len(failures)} video(s) failed:")
        for name, error in failures:
            print(f"  {name}: {error}")
    print_baseline(rows)


def write_baseline(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=BASELINE_COLUMNS,
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
