#!/usr/bin/env python3
"""Regression harness: rerun the counted windows and compare against the human.

Every config or detection change gets judged by this, not by eyeball. The set
lives in output/counttest/regression-set.json. It is gitignored, because it
names real videos of real people, and it never belongs in a public repository.
One entry per counted window:

    [{"label": "...", "video": "videos/x.MOV", "from": 24.0, "to": 48.0,
      "pulls": 1, "kicks": [20, 21]}]

`kicks`/`pulls` take a number or a [low, high] range, because a human count can
honestly be "20 or 21". The bar is the README's: at most 1 off per window. An
entry may carry {"tolerance": N, "reason": "..."} to widen its own bar. The
reason is mandatory and is printed on every run, so a widened bar can never
hide quietly.

    .venv/bin/python regression.py           # run the set
    .venv/bin/python regression.py --fresh   # re-extract landmarks first

Landmark tracks are cached in output/counttest/cache/ so a threshold change
tests in seconds. THE CACHE HOLDS EXTRACTION OUTPUT: anything changed inside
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

# Sets written before this tool was translated live under the old Dutch paths.
# Honoured so an existing set keeps working; new ones use the paths above.
LEGACY_SET_PATH = Path("output/teltest/regressieset.json")
LEGACY_CACHE_DIR = Path("output/teltest/cache")


def _span(wanted):
    lo, hi = (wanted, wanted) if isinstance(wanted, (int, float)) else (wanted[0], wanted[-1])
    return int(lo), int(hi)


def _resolve_paths():
    """Prefer the current layout, fall back to a set written before the rename."""
    if SET_PATH.exists() or not LEGACY_SET_PATH.exists():
        return SET_PATH, CACHE_DIR
    return LEGACY_SET_PATH, LEGACY_CACHE_DIR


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
        events = A.detect_events(track, signals)
        counts = {"pulls": sum(1 for e in events if e.kind == "PULL"),
                  "kicks": sum(1 for e in events if e.kind == "KICK")}
        # "tolerantie"/"reden" are the pre-rename spellings, still honoured.
        tolerance = int(entry.get("tolerance", entry.get("tolerantie", 1)))
        reason = entry.get("reason", entry.get("reden"))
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
