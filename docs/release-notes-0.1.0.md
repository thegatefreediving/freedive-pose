# freedive-pose 0.1.0

Draft. Not released yet: no tag and no GitHub release exist for this version.

The first release of a tool that has been used on real training sessions at The
Gate Freediving since September 2026. It is published at the point where the
numbers are good enough to be read by a coach and honest enough to be read by
someone who wants to check them.

## What it measures

Point it at an overhead video of a pool dive. Per attempt, where an attempt is
one dive rather than one video file, it reports:

- every pull, kick and turn with a timestamp;
- pulls per minute and kicks per minute, always separately, because they are
  different movements and a combined figure is no use to a coach;
- the kick rhythm: the median time between two kicks, with its spread;
- glide, in disciplines that glide: total time, share of the attempt, and the
  longest single glide;
- the same counts over the start, middle and end of the attempt, split 20/60/20,
  so a finish burst is visible rather than averaged away;
- laps, where turns were detected.

Output is an annotated video with a coach panel, a self-contained HTML report,
and CSV tables of events and attempts. There is a batch mode for building a
baseline across many videos, and an optional per-athlete history.

## How far the counts have been checked

Nine windows have been counted by hand and are rerun on every change.

| Discipline | Windows | Divers | Pulls | Kicks |
| --- | --- | --- | --- | --- |
| bifins | 6 | 4 | within one on every window | within one on five of six |
| no fins | 3 | 1 | within one on two of three | within one on all three |
| monofin | 0 | none | never counted | never counted |

Every figure the tool prints carries one of three labels: **tested**,
**indication** or **not tested**. Only bifin pulls are tested. Bifin kicks sit
at five of six windows, and holding one window out of the fitting puts only two
of six inside the bar, so they stay an indication. No-fins figures come from one
diver in one clip. Turn detection and glide have never been checked against a
human count at all.

## What it does not do

- It does not coach. It counts and times; reading what that means is a coach's
  job.
- It does not work on depth diving: moving camera, particles, vertical. Pool
  only.
- It has no web app, no upload, no accounts, and will not get them.
- Monofin is routed through the no-fins detector, which is built for a slow
  single tuck rather than a fast continuous undulation, so expect it to
  undercount.

## Privacy

No video, frame or body landmark leaves the machine. The one thing that tries
to is MediaPipe's Google usage-statistics uploader, which carries version
numbers, timings and frame counts and has no field for images or landmarks. The
README lists its fields and how to block it with a firewall.

## Tested on

- macOS on Apple silicon, Python 3.14.
- Windows 11 Pro x64, Python 3.14.10, installed by hand in PowerShell.
- Python 3.12, 3.13 and 3.14 all give identical counts on the nine counted
  windows, and identical pose extraction.
- Linux: **not tested.** Every pin has a Linux wheel, so nothing is known to
  prevent it, but nobody has run it there and no number from it has been
  checked.

Python 3.11 does not work: the pinned SciPy needs 3.12 or newer, so the install
refuses rather than misbehaving.

The pins in `requirements.txt` are not housekeeping. MediaPipe 1.0.1 crashes on
macOS on Apple silicon, and the OpenCV version changes the counts, so an upgrade
is a detection change and has to be rerun through `regression.py --fresh`.

## If you want to help

The most useful contribution is a window counted by hand, through the
**Counted window** issue form. Most of all a monofin window, where nothing is
established, or a second no-fins diver. See `CONTRIBUTING.md`. No footage is
ever needed, and none should ever be sent.
