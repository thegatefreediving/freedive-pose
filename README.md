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
- pulls per minute and kicks per minute, always separately. They are different
  movements and adding them up produces a figure no coach can use
- the kick rhythm: median seconds between kicks, with its spread
- glide, in disciplines that glide: total time, share of the attempt, longest
  single glide. See "What a gap between strokes means" below
- the same counts split over the start, middle and end of the attempt, so a
  finish burst is visible rather than averaged away
- laps, when turns were detected

Output per session:

| file | what it is |
| --- | --- |
| `<name>-report.html` | **one page a coach reads.** Self-contained, no internet needed. Timeline, the counts, start / middle / end, and the data quality verdict. Every figure carries one line of explanation and a trust label |
| `<name>-overlay.mp4` | the video with the skeleton, a timeline bar and a coach panel: time, lap, pulls, kicks and a glide timer, a card at each turn, a summary after the attempt |
| `<name>-attempts.csv` | one row per attempt |
| `<name>-events.csv` | one row per event |
| `<name>-summary.txt` | the readable version of the same thing |

There is also a batch mode for building a baseline across many videos, and an
optional per athlete history so one person can be followed over sessions.

## What a gap between strokes means

The seconds between two strokes mean two different things depending on the
discipline, so the tool reports it two different ways and will not guess.

| `--discipline` | what a gap is | what you get |
| --- | --- | --- |
| `dnf` | a real glide: pull, kick, then travel | glide total, glide share, longest glide |
| `bifins` | the kick rhythm of a continuous flutter | kick rhythm, **no glide figure** |
| `monofin` | the kick rhythm of a continuous undulation | kick rhythm, **no glide figure** |
| `unknown` (default) | we cannot tell | kick rhythm only |

This is not hair-splitting. On a real session the tool reported 74% glide while
the diver kicked the whole length: every gap over 0.8 s counted as glide, and at
a relaxed flutter the gaps between kicks are simply that long. The figure was
not slightly wrong, it was measuring something else.

Monofin follows bifins because a monofin dynamic is a continuous undulation of
the same shape; its only real glides are the push-off and the turn, and both
fall outside an attempt, which runs from the first stroke to the last. Nobody
has counted a monofin window yet, so that follows from the shape of the
discipline rather than from data.

## How well it counts

This is the part worth reading before anything else.

The only test that means anything is the count test: a person counts the pulls
and kicks in a window by hand, and the tool has to agree. The bar is at most one
off per window. Everything in the table below comes from counted windows held in
a regression set; no other figures are claimed.

| discipline | windows | divers | pulls | kicks |
| --- | --- | --- | --- | --- |
| bifins | 6 | 4 | **within one on every window** | within one on five of six |
| no fins | 3 | **1** | within one on two of three | within one on all three |
| monofin | 0 | none | never counted | never counted |

**Bifin pulls are tested.** Four divers, two camera setups, every window
within one.

**Bifin kicks: five of six.** The old detector counted the knee angle and had
been fitted to a single recording: it read 20 where a person counted 36. It
now counts each swing of the difference between the two legs, with the rhythm
taken from the footage itself rather than from a setting, and the total error
across the set fell from 55 to 5. Still labelled **indication**: fitting on
five windows and measuring on the sixth puts only two of six inside the bar,
so it is not yet shown to work on footage it was not fitted to.

**No fins is a different movement and has its own detector.** One kick is one
breaststroke draw-in of both legs together. Run through the fin detector it
read 49 kicks on a window a person counted 3. Counted on both legs together,
all three windows land inside the bar and hold up when each is held out of the
fitting. **All three windows are the same diver in one clip**, so they share
her technique, her body, the camera and the water: an encouraging result on a
weak sample, not a tested one. Both pulls and kicks in no-fins are
**indication**.

**Monofin runs through the no-fins detector and has never been counted.** That
detector is built for a slow single tuck rather than a fast continuous
undulation, so expect it to undercount.

Every figure the tool prints carries one of three labels, **tested**,
**indication** or **not tested**, and [`docs/metrics.md`](docs/metrics.md) says
for each number what it is, how it is calculated and which label it carries and
why. If a figure is not in that file it should not be in a report.

**If you count a window, that is the most useful thing you can contribute.**
Most of all a monofin window, where nothing is established, or a second
no-fins diver, which is what the result above is missing.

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

You need about 1 GB of space and ten minutes. No terminal knowledge.

1. **Check you have Python 3.** Open Terminal, type `python3 --version` and
   press enter. If it answers with a version number you are fine. If it offers
   to install developer tools, let it, or install Python from python.org.
2. **Put the folder somewhere you will find it again.** Not in iCloud Drive:
   the model file is large and syncing it wastes a morning.
3. **Double-click `install.command`.** macOS refuses the first time, because
   the file came from the internet. Right-click it, choose Open, then Open
   again in the dialogue.
4. **Install ffmpeg** if step 3 said it was missing. Not required, but without
   it the videos come out larger and in a codec some players dislike. Install
   Homebrew from brew.sh, then `brew install ffmpeg`.
5. **Put a video in `videos/` and double-click `analyse.command`.** The first
   run downloads the pose model, about 30 MB, so give it a minute of internet.
   After that the tool never needs the network again.

The report opens by itself when it finishes. Everything else lands in `output/`.

From a terminal, if you prefer:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### Why the versions are pinned, and why you should not bump them

- **MediaPipe 1.0.1 crashes on macOS on Apple silicon.** The pose graph aborts
  on startup, in every running mode and with the CPU delegate forced. 0.10.35
  is the newest version that runs here.
- **The Python 3.14 wheels ship the Tasks API only.** The old
  `mediapipe.solutions.pose` interface, and with it `model_complexity`, is not
  in them. The "heavy" model bundle is the same network `model_complexity=2`
  used to select.

Both were found by hitting them. If you upgrade and it stops working, that is
why. Say which macOS and which chip you tested on, and rerun `regression.py
--fresh` before trusting any number afterwards.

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
| `--discipline` | `dnf`, `bifins` or `monofin`. Decides whether a gap is reported as glide or as rhythm, and figures do not carry across disciplines |
| `--debug-overlay` | draw the step-0 panel (tracking confidence per body part) instead of the coach panel. Use it when checking a new camera setup |
| `--athlete LABEL` | append this session to `athletes/LABEL.csv` to follow one person over time |
| `--name LABEL` | output basename. Use a dive label, not a swimmer's name |

Start with `--overlay-only --debug-overlay` on any new camera setup. It prints
the share of frames in which a diver was found, refuses to detect events below
70%, and writes the overlay with the tracking panel so you can see what the
skeleton actually sat on. A skeleton can be present and confidently wrong, so
watch it before believing a number.

Set `--discipline`. Without it the tool withholds the glide figures rather than
guess which kind of gap it is looking at.

## Filming

The tool is only as good as the footage, and most of its failures are filming
problems rather than software problems.

1. **Use a tripod, or rest the camera on something.** Camera movement rotates the
   diver in the image without the diver turning. It is compensated for, but every
   measurement is then read off a moving reference.
2. **Film close, and keep the whole lane and the fins in frame.** This is the
   one that bites hardest. On a wide overhead shot the skeleton has been seen to
   lock onto a dark T-shaped lane marking on the pool floor and produce events
   from it, and the model card puts people further than about four metres from
   the camera out of scope. It is not only the tool's problem: of seven windows
   picked for a count test, two could not be counted by a person either, because
   the fins left the frame. If a human cannot count it, it cannot be used to
   check the tool.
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
