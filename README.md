# freedive-pose

Built at The Gate Freediving, Dahab.

Pose analysis for pool freediving. Point it at a video of a dynamic length and it
returns a timeline of every pull, kick and turn, the glide between them, and how
the tempo changes from the start of the attempt to the finish. It runs on a
laptop. Nothing is uploaded and no footage leaves the machine.

It is a measuring instrument, not a coach. It counts; you interpret.

## What it measures

Per attempt, where an attempt is one dive rather than one video file:

- pulls, kicks and turns, each with a timestamp
- glide: total time, share of the attempt, longest single glide
- stroke rate, and the same figures split over the start, middle and end of the
  attempt, so a finish burst is visible rather than averaged away
- laps, when turns were detected

Output is an annotated video with the skeleton and a timeline bar, a CSV of
events, a CSV of attempts, and a readable summary. There is also a batch mode for
building a baseline across many videos, and an optional per athlete history so
one person can be followed over sessions.

## How well it counts

This is the part worth reading before anything else.

The only test that means anything is the count test: a person counts the pulls
and kicks in a window by hand, and the tool has to agree. The bar is at most one
off per window. Everything in the table below comes from counted windows held in
a regression set; no other figures are claimed.

| discipline | counted windows | counters | pulls | kicks |
| --- | --- | --- | --- | --- |
| bifins | 2 | 1 | exact on both windows | one within the bar (19 against 20 to 21), one three over (28 against 25) |
| DNF | 0 | none | not counted | not counted |
| monofin | 0 | none | not counted | not counted |

The window that reads three over starts on the wall push-off, where the splash
hides kicks the counter could not see. That is why the counting protocol below
says to start a window after the push-off settles, and the window is kept in the
set with its reason written down rather than quietly dropped.

**So: bifin kicks are roughly right and bifin pulls were exact on two windows
counted by one person. Nothing is established for DNF or monofin.** If you count
a window in any discipline, that is the most useful thing you can contribute.

### Running the count test yourself

1. Pick a 30 second stretch, starting after the push-off has settled, and note
   the start and end time.
2. Watch it and count pulls and kicks by hand. Write them down before looking at
   the tool.
3. Run the same window:

   ```bash
   .venv/bin/python analyse.py videos/session.mp4 --from 20 --to 50 --no-video
   ```

4. Compare with the pull and kick counts in the summary.

If it is more than one off, the thresholds need adjusting, not the count. They
all sit in one config block at the top of `analyse.py`, and every change to them
has to be rerun through `regression.py` first. See `CONTRIBUTING.md`.

## Install

Tested on macOS with Python 3.14. Linux and Windows are not tested; the
dependencies are cross-platform but nobody has run it there, so treat it as
unknown rather than supported.

Without a terminal, on macOS: double-click `install.command` once, then drop
videos into `videos/` and double-click `analyse.command`.

From a terminal:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

ffmpeg is a system requirement for good h264 output. Without it the tool still
runs and still writes an mp4 using OpenCV's own encoder, which produces larger
files in a less portable codec, and it says so on every run.

```bash
brew install ffmpeg
```

The pose model, about 30MB, downloads itself on the first run into `models/`,
which is gitignored.

Read the top of `requirements.txt` before changing any pin. MediaPipe 1.0.1
crashes on macOS arm64 inside the pose graph, and the Python 3.14 wheels ship the
Tasks API only, so the old `solutions.pose` interface is not available.

## Use

```bash
# step 0: judge tracking quality first, no event detection
.venv/bin/python analyse.py videos/session.mp4 --overlay-only

# full run: annotated video, events, attempts and a summary
.venv/bin/python analyse.py videos/session.mp4
```

| flag | what it does |
| --- | --- |
| `--from S` / `--to S` | analyse only that window, in seconds. Timestamps stay in source-video time |
| `--no-video` | numbers only, no overlay rendered, about twice as fast |
| `--discipline` | `dnf`, `dyn-bi` or `dyn`. Figures do not carry across disciplines |
| `--athlete LABEL` | append this session to `athletes/LABEL.csv` to follow one person over time |
| `--name LABEL` | output basename. Use a dive label, not a swimmer's name |

Start with `--overlay-only` on any new camera setup. It prints the share of
frames in which a diver was found and refuses to detect events below 70%, and it
writes the overlay so you can see what the skeleton actually sat on. A skeleton
can be present and confidently wrong, so watch it before believing a number.

## Filming

The tool is only as good as the footage, and most of its failures are filming
problems rather than software problems.

1. **Use a tripod, or rest the camera on something.** Camera movement rotates the
   diver in the image without the diver turning. It is compensated for, but every
   measurement is then read off a moving reference.
2. **Film close. Avoid wide shots.** This is the one that bites hardest. On a wide
   overhead shot the skeleton has been seen to lock onto a dark T-shaped lane
   marking on the pool floor and produce events from it. It is also what the model
   itself asks for: the model card puts people further than about four metres from
   the camera out of scope.
3. **Start the window after the push-off.** The splash around a push-off both
   hides kicks from a human counter and adds kicks for the detector, which makes
   the comparison meaningless at exactly the point you are trying to measure.
4. **Overhead, with a little angle, head in shot.** Straight down tracks best, but
   a diver seen perfectly from above is nearly symmetric head to toe and the model
   begins swapping the two. The model card puts "head is not visible" out of scope
   as well.
5. **One attempt per clip,** or a clear rest between attempts.
6. **Compression is not the problem.** Clips that arrived through a messaging app
   at 576 by 768 still tracked at 99.5% and 91.0%.

Every run ends with a data quality block that checks these and says, in plain
words, what is wrong with the clip you just gave it.

## Privacy

Training videos show real, identifiable people. They are personal data, and this
tool is built on that assumption rather than around it.

- Everything runs locally. There is no upload, no hosting and no cloud
  processing, and that is a fixed property rather than a current phase.
- `videos/`, `output/`, `models/` and `athletes/` are gitignored and stay that
  way. Never commit a video, a frame export, a landmark file, or a filename that
  identifies a swimmer.
- A per athlete history is a personal data record. The label is yours to choose
  locally and should not be somebody's full name.
- **Ask before you film.** If you are recording students rather than yourself,
  get their consent first, and tell them what the footage is used for. This is
  easy to arrange before a session and awkward afterwards.

The pose model's own card puts any form of surveillance or identity recognition
explicitly out of scope. So does this project.

## Licence

Apache License 2.0. See `LICENSE`.

The pose model is MediaPipe BlazePose GHUM 3D, downloaded at first run from
Google's storage and not redistributed here. Its model card gives it under the
Apache License 2.0 as well:

- model card: <https://storage.googleapis.com/mediapipe-assets/Model%20Card%20BlazePose%20GHUM%203D.pdf>
- documentation: <https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker>

The card also records limits that matter here: the model tracks a single person,
treats subjects beyond roughly four metres as out of scope, and expects the head
to be visible.

Dependencies and their licences are listed in `NOTICE`.

## Contributing

The most valuable contribution is a counted window, especially in DNF or monofin.
See `CONTRIBUTING.md` for the rules, which are short and mostly about not putting
anyone's video in git.
