# Contributing

The rules below are not style preferences. Two of them exist because real people
are filmed, and two because this tool has already been wrong in ways that looked
convincing.

## Never put footage or people in git

`videos/`, `output/`, `models/` and `athletes/` are gitignored. Keep it that way.

- No video, no frame export, no landmark cache, no regression set.
- No filename that identifies a swimmer, in a commit, a branch name or an issue.
- No screenshots of the overlay with a recognisable person in them.

If you are filming people other than yourself, get their consent before you
record and tell them what the footage is for.

Check your diff before every commit. `git grep` for names and for video
extensions costs a second and the alternative is published personal data.

## Every detection change goes through the regression first

The thresholds at the top of `analyse.py` are calibrated against windows that a
person counted by hand. Changing one without rerunning those windows is how a
detector gets quietly worse while looking better on the clip in front of you.

```bash
.venv/bin/python regression.py           # seconds, off cached landmarks
.venv/bin/python regression.py --fresh   # re-extract first
```

The counts must not move when you change what happens *after* counting. The
0.1 release reworked glide, the per-minute figures and the whole report, and
the regression came out with identical pulls and kicks on every window. If
yours does not, you changed detection without meaning to.

Pass `--fresh` after changing anything inside `extract_track`. The cache stores
extraction output, so changes to candidate selection or teleport rejection are
invisible to a cached run and you will be testing the old behaviour.

If the regression goes red after your change, the change is wrong. Do not widen
a window's tolerance to make it pass. A widened bar needs a written reason, and
that reason is printed on every run from then on, so it cannot hide.

## Counted windows are the most useful thing you can send

The README carries a table of every window that has been counted by hand and
how close the tool came. Read it before you start: it says what is established
and what is not, and it is the thing your count would change.

If you count a window by hand, that is a real contribution. Open an issue using
the **Counted window** form, which asks for everything the count needs to be
usable. **Do not attach the video**, and do not name the swimmer.

Three kinds of window help most, in this order:

1. **Monofin.** Nothing at all has been counted. The tool currently runs
   monofin through the no-fins detector, which is built for a slow single tuck
   rather than a fast continuous undulation, so there is every reason to think
   it is wrong and no measurement either way.
2. **No fins, from a diver who is not already in the table.** What is there
   now is one person in one clip, so it shares one technique, one body, one
   camera position and one pool. A second diver is what turns that from
   encouraging into evidence.
3. **Bifins, from a recording that is not already in the table.** This is the
   discipline with the most counted windows and it is still the one where
   holding a window out of the fitting shows the detector does not yet
   generalise. New recordings are worth more than new windows from the same
   footage.

Count after the push-off has settled. The splash hides kicks from you and adds
them for the detector, which makes that stretch useless for comparison.

## A figure in the video cannot carry a footnote

The overlay and the HTML report show the same numbers as `attempts.csv`,
because they read the same objects rather than recalculating. Keep it that way.
If you add a figure, add it in one place and let all three read it.

Every figure shown to a person carries its trust label: tested, indication or
not tested. A video gets screenshotted and shared, and the caption does not
travel with it, so the label belongs inside the frame.
[`docs/metrics.md`](docs/metrics.md) is the source for those labels: if a
figure is not in that file, it does not belong in a report, and a new figure
goes in there in the same commit that adds it.

## Watch the overlay before you believe a number

A skeleton can be present, confident and on the wrong object. Two real failures
so far: the model locking onto a dark lane marking on the pool floor in a wide
shot, and swapping head for feet on a streamlined diver seen from directly
above. Both produced plausible numbers.

Run `--overlay-only` on any new camera setup before you read a single figure.

## Do not change the MediaPipe or OpenCV pin casually

`requirements.txt` pins `mediapipe==0.10.35`, and the reason is written at the
top of that file. MediaPipe 1.0.1 crashes on macOS arm64 inside the pose graph,
in every running mode and with the CPU delegate forced. The Python 3.14 wheels
also ship the Tasks API only, so `solutions.pose` and its `model_complexity`
argument no longer exist; the "heavy" model bundle is the same network that
`model_complexity=2` used to select.

OpenCV is pinned on `opencv-contrib-python`, the package mediapipe actually
depends on, because a pin on `opencv-python` controlled nothing. Treat an OpenCV
upgrade as a detection change: on 5.1 the counted windows come out differently,
because frame decoding and the camera-motion estimate both live in OpenCV.

If you bump either, say which platform you verified on, and rerun the
regression with `--fresh`.

## Scope

This is a measuring instrument. It counts strokes and reports time; it does not
give coaching advice, and it stays local. No web app, no upload, no accounts, no
cloud processing.

## Language

Code, comments and documentation in English. Prose follows the house voice:
British English, calm, no superlatives.
