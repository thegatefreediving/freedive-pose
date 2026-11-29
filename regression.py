#!/usr/bin/env python3
"""Regression harness: rerun the counted windows and compare against the human.

Every config or detection change gets judged by this, not by eyeball. The set
lives in output/counttest/regression-set.json (gitignored: it names real videos
and real people), one entry per counted window:

    [{"label": "...", "video": "videos/x.MOV", "from": 24.0, "to": 48.0,
      "discipline": "bifins", "pulls": 1, "kicks": [20, 21]}]

`discipline` picks the detector, the same way `analyse.py --discipline` does.
Leave it out and the window is measured as "unknown".

`kicks`/`pulls` take a number or a [low, high] range (a human count can honestly
be "20 or 21"). The bar is the README's: at most 1 off per window. An entry may
carry {"tolerance": N, "reason": "..."} to widen its own bar; the reason is
mandatory and printed, so a widened bar can never hide quietly. Sets written
before 27-10-2026 used the Dutch spellings and the old paths; both are still
honoured, so one set works in this checkout and in the public one.

    .venv/bin/python regression.py           # run the set
    .venv/bin/python regression.py --fresh    # re-extract landmarks first

Landmark tracks are cached in output/counttest/cache/ so a threshold change tests
in seconds. THE CACHE HOLDS EXTRACTION OUTPUT: anything changed inside
extract_track itself (candidate selection, teleport rejection) is invisible to
a cached run, so pass --fresh after touching that code.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

import analyse as A

SET_PATH = Path("output/counttest/regression-set.json")
CACHE_DIR = Path("output/counttest/cache")

# The names this project used before 27-10-2026. An existing set keeps working
# untouched rather than being migrated, so the ground truth is never rewritten
# by a tooling change.
LEGACY_SET_PATH = Path("output/teltest/regressieset.json")
LEGACY_CACHE_DIR = Path("output/teltest/cache")
# Entry keys used before the same rename. Kept on one line so a translation
# pass cannot quietly turn the fallback into a second lookup of the new key.
LEGACY_KEYS = {"tolerance": "tolerantie", "reason": "reden"}  # pre-rename


def _resolve_paths():
    """Prefer the current layout, fall back to a set written before the rename."""
    if SET_PATH.exists() or not LEGACY_SET_PATH.exists():
        return SET_PATH, CACHE_DIR
    return LEGACY_SET_PATH, LEGACY_CACHE_DIR


def _span(wanted):
    lo, hi = (wanted, wanted) if isinstance(wanted, (int, float)) else (wanted[0], wanted[-1])
    return int(lo), int(hi)


def _load_track(entry, refresh, cache_dir):
    name = f"{entry['label']}-{entry['from']}-{entry['to']}"
    path = cache_dir / f"{name}.npz"
    if path.exists() and not refresh:
        d = np.load(path)
        return A.Track(xy=d["xy"], visibility=d["visibility"], detected=d["detected"],
                       camera_angle=d["camera_angle"], camera_step=d["camera_step"],
                       fps=float(d["fps"]), width=int(d["width"]), height=int(d["height"]),
                       start_frame=int(d["start_frame"])), True
    track = A.extract_track(Path(entry["video"]), entry["from"], entry["to"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, xy=track.xy, visibility=track.visibility,
                        detected=track.detected, camera_angle=track.camera_angle,
                        camera_step=track.camera_step, fps=track.fps,
                        width=track.width, height=track.height,
                        start_frame=track.start_frame)
    return track, False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true",
                    help="re-extract landmarks instead of using the cache")
    args = ap.parse_args()

    set_path, cache_dir = _resolve_paths()
    if not set_path.exists():
        sys.exit(f"No regression set at {SET_PATH}. See the docstring for the format.")
    if set_path != SET_PATH:
        print(f"Using the pre-rename set at {set_path}.\n")
    entries = json.loads(set_path.read_text())
    if not entries:
        sys.exit("The regression set is empty.")

    print(f"Regression set: {len(entries)} counted window(s), bar = at most 1 off.\n")
    header = f"{'window':<12} {'kind':<6} {'human':>7} {'tool':>5} {'off':>4}  verdict"
    print(header)
    print("-" * len(header))
    failures = 0
    for entry in entries:
        track, cached = _load_track(entry, args.fresh, cache_dir)
        signals = A.compute_signals(track)
        # Without this the whole set would be measured with the bifin setting,
        # and a DNF window would be judged by a flutter's detector.
        events = A.detect_events(track, signals,
                                 entry.get("discipline", "unknown"))
        counts = {"pulls": sum(1 for e in events if e.kind == "PULL"),
                  "kicks": sum(1 for e in events if e.kind == "KICK")}
        tolerance = int(entry.get("tolerance",
                                  entry.get(LEGACY_KEYS["tolerance"], 1)))
        reason = entry.get("reason") or entry.get(LEGACY_KEYS["reason"])
        if tolerance != 1 and not reason:
            sys.exit(f"{entry['label']}: a widened tolerance needs a 'reason'.")
        for kind in ("pulls", "kicks"):
            lo, hi = _span(entry[kind])
            got = counts[kind]
            off = 0 if lo <= got <= hi else min(abs(got - lo), abs(got - hi))
            ok = off <= tolerance
            failures += 0 if ok else 1
            human = str(lo) if lo == hi else f"{lo}-{hi}"
            note = "" if not cached else " (cache)"
            if tolerance != 1:
                note += f" [bar {tolerance}: {reason}]"
            print(f"{entry['label']:<12} {kind:<6} {human:>7} {got:>5} {off:>4}  "
                  f"{'ok' if ok else 'FAIL'}{note}")

    print()
    if failures:
        sys.exit(f"{failures} check(s) beyond the bar. Count first, tune second.")
    print("All windows within the bar.")


if __name__ == "__main__":
    main()
