# What the numbers mean

Every number the tool produces, how it is calculated, what a coach can do with it,
and how far it can be trusted today. If a number is not in this file, it should not
be in a report.

Last updated 29-11-2026 (fourth pass: turns and glide). When a threshold in `analyse.py` changes, change it here in
the same commit.

## How far to trust a number

Each number carries one of three labels:

- **Tested:** checked against a human count on real footage, within the stated margin.
- **Indication:** calculated from tested events, so usable for comparisons (this diver
  against last month, against the group), not as an absolute figure.
- **Not tested:** nobody has checked it against a count yet. Read it as a hint at most.

A number is only as good as the footage. See "Data quality" below: a clip that fails
those checks gives numbers that look exact and mean little.

## What the tool sees

MediaPipe finds 33 points on the body in every frame (shoulders, hips, knees, ankles,
wrists and so on). From those points the tool detects four kinds of event, each with
a timestamp. Everything else is counted or measured between these events.

| Event | How it is detected | Trust |
|---|---|---|
| **KICK (fins)** | Each extreme of the difference between the two projected leg lengths. See "How a kick is counted" below. | **Indication.** Five of six counted bifin windows inside the bar; leave-one-out 2 of 6. |
| **KICK (no fins)** | Each fast draw-in of both legs together: one breaststroke movement. | **Indication.** Three counted windows, all inside the bar, leave-one-out 3 of 3. **All three are one diver in one clip.** |
| **PULL** | The hands travel from a reach to the hips, measured along the body axis (hips to shoulders) in torso lengths, so camera distance does not matter. Only a real reach-then-drop cycle counts: hands resting at the hips while the body rolls do not. | **Tested on bifins only** (20-9-2026): exact on two counted windows. DNF: not tested, and earlier DNF pull counts are suspect. |
| **TURN** | The body axis rotates more than 110 degrees within 1.2 s, stays turned, the torso still lies flat, swimming continues, **and the direction of travel reverses**. The camera's own rotation and translation are subtracted first. | Not tested. |
| **SURFACE** | A large rotation after which the diver stops swimming or comes upright. Never splits a lap. | Not tested. |

A "stroke" in the rest of this file means a pull or a kick.

## What a gap between strokes means (4-11-2026)

The same measurement, seconds between two strokes, means two different things
depending on the discipline, so the tool reports it two different ways. Set
`--discipline`; without it, no glide figure is given at all.

| Discipline | What a gap is | What is reported |
|---|---|---|
| **dnf** | A real glide: pull, kick, then travel | Glide total, glide share, longest glide |
| **bifins** | The kick rhythm of a continuous flutter | Kick rhythm. **No glide figure** |
| **monofin** | The kick rhythm of a continuous undulation | Kick rhythm. **No glide figure** |
| **unknown** | We cannot tell which | Kick rhythm only |

**Why bifins has no glide.** On the session of 18-10 the tool reported 74% glide
while the diver kicked throughout the length. Every gap over 0.8 s counted as
glide, and at a relaxed flutter the gaps between kicks are simply that long. The
figure was not slightly wrong, it was measuring something else entirely.

**Why monofin follows bifins (decision, 4-11-2026).** A monofin dynamic is a
continuous undulation, the same shape as a flutter. Its only genuine glides are
the push-off and the moment after a turn, and both fall outside an attempt,
which runs from the first stroke to the last. So a glide figure for monofin
would be made almost entirely of kick rhythm, exactly as it was for bifins.
Nobody has counted a monofin window yet, so this follows from the shape of the
discipline rather than from data; revisit it when one is counted.

**Why unknown gets nothing.** The tool cannot see from the footage which
discipline it is watching. A figure that could be either a glide or a rhythm is
a figure that cannot be defended, so it is left out and the run says why.

The kick rhythm is shown for every discipline, because the median time between
two kicks is a plain measurement rather than an interpretation.

## Per attempt

One video can hold a warm-up, several attempts and time at the wall. An attempt is a
run of strokes with no gap longer than 8 s (`ATTEMPT_MAX_STROKE_GAP_S`), with at least
4 strokes. **It runs from the first stroke to the last**, not from push-off to wall,
because neither is visible reliably. Every duration is therefore slightly shorter than
the real dive.

| Number | Calculation | What a coach looks at | Trust |
|---|---|---|---|
| Duration | last stroke minus first stroke | the base for everything below | Indication |
| Pulls | count inside the attempt | strokes per length: efficiency | Tested (bifins), within 1 on all six counted windows / not tested (DNF, monofin) |
| Kicks | count inside the attempt | strokes per length: efficiency | **Indication everywhere**, see KICK above |
| Turns, laps | count of turns; the attempt is split into laps at each turn | pulls and kicks per lap | Not tested |
| **Pulls per minute** | pulls over the duration | calm or rushed, for the arms | Indication |
| **Kicks per minute** | kicks over the duration. **Never added to the pulls:** 11 pulls and 71 kicks reading as one rate is a figure no coach can use | calm or rushed, for the legs | Indication |
| **Kick rhythm** | the median time between two kicks, with the 25th to 75th percentile as the spread | is the rhythm steady, and does it hold | Indication |
| Glide total, glide share | every stretch between the **end** of one stroke and the **start** of the next, longer than 0.8 s (`GLIDE_MIN_S`); share = glide time over duration. **DNF only** | patience and oxygen economy | Indication. The 0.8 s threshold decides the number: move it and the share moves |
| Longest glide | the largest single gap. **DNF only** | how long a diver holds a glide | Indication |
| Start, middle, end | the same counts over the first 20%, middle 60% and last 20% of the attempt (`PHASE_SPLIT`). A glide crossing a boundary counts only for the part inside the phase | does the diver speed up at the end (contractions, unease) or hold the rhythm | Indication. Only meaningful for attempts of 20 s or more |
| Finish ratio | the rate of **one stroke kind** at the end divided by its rate at the start; above 1.15 reads as a wind-up, below 0.85 as a fade. Empty when the start phase holds fewer than 3 of that kind, because the denominator would be noise | the same question in one number | Indication, **but see known problems** |

The readable summary and the overlay show the finish ratio only for the stroke
the discipline is about, because a bifin diver's "pulls finish ratio 0.00" is
arithmetically true and useless. `attempts.csv` keeps both.

## Data quality

Printed on every run. If a clip fails these, fix the filming, not the thresholds.

- **Tracking:** the share of frames in which the diver was found. Under 70% the run
  warns; for the baseline an attempt needs over 80%.
- **Camera rotation:** how far the camera turned over the clip. Over 45 degrees the run
  warns; over 90 the attempt stays out of the baseline.
- **Head-for-feet swaps:** how often the model swapped head and feet (seen from above, a
  streamlined diver looks similar both ways). Swaps are corrected, but over 5% the run
  warns and over 10% the attempt stays out of the baseline.
- **Attempt length:** under 20 s the start, middle and end split means little; under
  15 s the attempt stays out of the baseline.

## Fixed in 0.1 (4-11-2026)

1. ~~Stroke rate mixes pulls and kicks.~~ Gone. Everything is pulls per minute
   and kicks per minute, in the summary, the report, `attempts.csv`, the athlete
   history, the baseline and the overlay.
2. ~~Glide share above 100%.~~ A gap was credited in full to the phase its
   closing stroke fell in, so a phase could be charged with seconds that lay
   outside it: the end phase of 18-10 read 109%. Glides are split across phases
   by overlap now, the three phases add up to the attempt total, and that end
   phase reads 97%. `verify_shares` stops the run outright if any share ever
   exceeds 100% again.
3. ~~Glide reported where a discipline does not glide.~~ See the discipline
   table above.

## How a kick is counted (29-11-2026, second pass)

**The signal is the projected leg length**, the hip-to-ankle distance divided
by torso length, per leg. Seen from overhead the knee barely bends in
projection: the knee angle carries 14 to 37 per cent of its energy at the rate
a person counts, the leg length 54 to 75 per cent, in every counted window. An
angle between two short vectors amplifies pixel noise; a distance does not.

**Strokes are counted on the difference between the legs.** A flutter is
antiphase by definition, so the difference swings once per cycle and each of
its extremes is one leg's stroke. Anything both legs do together, body roll or
a camera that moved, cancels instead of being counted. This is what repaired
bifin-b: its first seconds after the push-off show both legs moving
identically, which is not a kick, and the difference removes it.

**The rhythm comes from the signal, not from a setting.** The autocorrelation
of the difference gives the cycle length. Three things that needs: the signal
smoothed first, or jitter wins at the shortest lag; the search started after
the first trough, or the shoulder at lag zero wins; and an octave check, or a
clean oscillation is read at twice its period and every count halves.

Two of the three numbers follow from that rhythm rather than being fitted:

- the band-pass is one octave either side of it (`KICK_BAND_OCTAVE`);
- a stroke cannot follow the last sooner than 0.55 of a cycle
  (`KICK_MIN_SPACING_OF_PERIOD`), because a cycle holds exactly two.

**One number is fitted:** `KICK_PROMINENCE_OF_SWING`, how far an extreme must
stand out of the signal's own swing. It is 0.55, chosen on six windows.

**Known limitation:** the rhythm is estimated per clip, not per attempt. For
the counted windows these are the same thing, so the regression set cannot
tell the difference. On a session holding a warm-up and three dives at
different tempos, one estimate is a compromise.

## The no-fins kick (29-11-2026)

A no-fins kick is one breaststroke movement: both legs draw in together and
drive out together, slowly and hugely. It is a different movement from a
flutter and needs a different detector. Run through the flutter detector, the
first counted no-fins window read **49 kicks against a human count of 3**,
because with both legs moving as one the difference between them is noise and
every tremor in it became a stroke.

**The signal is both legs together**, the mean projected leg length. On an
overhead view it collapses and springs back once per kick, which is unmistakable:
three windows, three dips each, three counted kicks each.

**What is counted is the speed of the draw-in, not its depth.** One window
shows tracking drifting away and back over seven seconds, as deep as a real
tuck. A real tuck takes under a second. Peaks in the rate of shortening
separate the two cleanly; peaks in depth do not.

The threshold is 4.5 times the signal's own typical rate of change, so it
carries to a diver who is bigger, nearer or filmed at another resolution. The
one absolute number is that a breaststroke kick cannot repeat within a second,
which is physiology rather than a fit.

**Monofin uses this same route and has never been counted.** A monofin
undulation is symmetric like a breaststroke kick but fast and continuous, so
this detector, tuned for a slow single tuck, will almost certainly undercount
it. Treat monofin figures as a hint.

## A turn reverses the direction of travel (29-11-2026)

On one session the tool found two turns inside the first six seconds, giving
laps of 4.2 and 6.1 seconds, so the overlay announced "lap 3" while the diver
was still on his first length.

A fixed minimum lap time was the obvious patch and it is the wrong one, because
nobody can know in advance how short a lap can be: it depends on the pool, the
diver and how much lane the camera sees.

**What was asked first, and what it gave.** The suggestion was to derive the
minimum from how long the diver takes to cross the frame. Measured: the camera
follows the diver and sees three to four torso lengths of lane, and the diver
covers two torso lengths a second, so crossing the frame takes about 1.7
seconds. That does not exclude a 4.2 second lap. It is a real bound and far too
weak to settle anything, so it is used only to space out candidates and the
fixed 4-second constant is gone.

**What settles it is the meaning of the word.** A turn reverses the direction
of travel. Measuring the diver's pool-relative path three seconds either side
of each candidate separates them completely:

| Candidate | Angle between travel before and after | |
|---|---|---|
| 4.3 s | 23 degrees | kept going, not a turn |
| 10.4 s | 9 degrees | kept going, not a turn |
| 27.9 s | 179 degrees | turned |
| 51.4 s | 160 degrees | turned |

A candidate that rotates the body axis without reversing the travel is the
diver rolling, or the axis estimate wobbling. It is dropped: not a lap
boundary, and not a surface either. That session now reads three laps of 27.8,
23.6 and 26.0 seconds.

**Turn detection stays "not tested."** No human has counted turns in any
window. This removes a failure anyone could see; it does not make the count
measured.

## A stroke takes time (29-11-2026)

A no-fins attempt reported **99% glide** over 27.9 seconds containing 15
strokes. It cannot be: the strokes have to happen somewhere in those seconds.

The cause was that a stroke was a moment. Glide was the gap from one stroke's
timestamp to the next, so the gaps tiled the whole attempt and nearly all of
them cleared the 0.8 second bar.

**A stroke now carries a length, measured from the signal.** A stroke has a
resting shape and a working shape: in no fins the legs are straight through the
glide and drawn up through the kick, and the arms sit at full reach through the
glide and travel through the pull. The movement lasts as long as the signal
stays displaced past the midpoint between the two. Glide is the time between
the end of one stroke and the start of the next.

That measurement replaced a first attempt that took the width of a peak in the
rate of change. On a signal with a wandering baseline it gave a breaststroke
kick a length of 8.7 seconds, and the stroke lengths added up to 43.7 seconds
inside a 27.9 second attempt, which is its own proof that it was wrong.

The same clip now reads **42% and 33% glide** on its two attempts, with pulls
of about two seconds and kicks of about half a second. **Glide stays
"indication":** nobody has timed a stroke by hand, so what is fixed here is an
impossible number, not an unverified one.

## Where the kick count stands (29-11-2026, third pass)

| Window | Rhythm implies | Tool | Human | Off |
|---|---|---|---|---|
| bifin-a | 23.6 | 21 | 20-21 | 0 |
| bifin-b | 36.4 | 26 | 25 | 1 |
| bifin-c | 36.4 | 36 | 36 | 0 |
| bifin-d | 36.4 | 37 | 35 | **2** |
| bifin-e | 34.4 | 34 | 33 | 1 |
| bifin-f | 36.6 | 35 | 34 | 1 |

Five of six inside the bar, against one of six before. Total error 5 against
55.

### No fins

| Window | Tool | Human | Off |
|---|---|---|---|
| dnf-a | 2 | 3 | 1 |
| dnf-b | 3 | 3 | 0 |
| dnf-c | 3 | 3 | 0 |

All three inside the bar. Leave-one-out is **3 of 3**, and the constant the
folds choose barely moves: 4.5, 4.8, 5.0.

**That is a good result on a weak sample.** All three windows are the same
diver in the same clip, so they share one diver's technique and body, the camera
position and the water. Leave-one-out across three windows of one dive tests
the constant, not the diver. A second diver could undo this.

Pulls in no-fins are within one on two of the three windows and two out on the
third, so they are an indication rather than a measurement as well.

**bifin-d is the one still out.** The signal's own rhythm implies 36.4 strokes
over that window and the tool finds 37; the human counted 35. The tool is one
stroke from the periodicity the footage shows and the count is 1.4 from it, so
this is a disagreement at the edge of what the signal can settle, not a
detector that has lost the rhythm.

### Leave-one-out: 2 of 6

Fitting on five windows and measuring on the sixth, each in turn, puts two of
the six held-out windows inside the bar.

| Held out | Constant fitted on the other five | Result | Off |
|---|---|---|---|
| bifin-a | 0.55 | 21 | 0, ok |
| bifin-b | 0.50 | 28 | 3 |
| bifin-c | 0.95 | 28 | 8 |
| bifin-d | 0.55 | 37 | 2 |
| bifin-e | 0.60 | 31 | 2 |
| bifin-f | 0.55 | 35 | 1, ok |

Four of the six folds land on 0.50 to 0.60, which is the setting that ships.
The fold holding out bifin-c picks 0.95 instead, and at 0.95 bifin-c reads 28
rather than 36. Both settings are defensible on five windows and they disagree
by eight strokes on the sixth, which is the plain meaning of six windows being
too few to pin a constant the answer is sensitive to.

**So the kick count stays "indication".** It is much closer than it was, and it
is not yet shown to work on footage it was not fitted to. What would settle it
is more counted windows, from recordings not in the set, rather than more
tuning on these six.

## What the earlier pass found (29-11-2026, first pass)

The count test of 29-11 added four bifin windows from three recordings and
three more divers. Pulls came out within one everywhere. Kicks failed on all
four, in both directions, so the cause is not one threshold sitting too high
or too low.

| Window | Footage | Human | Tool | Cause, measured |
|---|---|---|---|---|
| bifin-c | 1920x1080, torso 305 px | 36 | 20 | **Was 1.** The window started mid-video and the teleport rejector anchored on a stray 11 px detection, which set the allowed step to under 4 px and rejected 588 of 600 real detections. Fixed: the scale is now the clip's median torso, and the window tracks at 99.3%, the same as inside a full run. What remains is the signal problem below. |
| bifin-d | 1080x1920, torso 283 px | 35 | 19 | Tracked at 99.5% with full knee and ankle visibility, but the apparent knee bend over the whole window has a standard deviation of 2.7 degrees. Seen from this angle the kick barely bends the knee in projection, so a knee-angle detector has almost nothing to find. |
| bifin-e | 478x850, torso 83 px | 33 | 39 | The smallest subject in the set. Landmark jitter on an 83 px torso produces a median joint-angle velocity of 32 deg/s against 15 deg/s on the large-subject windows, which is enough spurious movement to clear a 42 deg/s threshold. Over-count. |
| bifin-f | 478x850, torso 119 px | 34 | 23 | Same recording, diver nearer. The left leg yields 17 peaks and the right only 6: from this angle one leg hides behind the other for much of the window. Under-count. |
| bifin-b | 1920x1080 | 25 | 30 | Was 28, now 30. The teleport fix lifted tracking through the push-off splash, so the tool now sees kicks the counter could not. The window starts on the wall, which the counting protocol says to avoid. A data problem rather than a detector one. |

**The common cause: the knee angle is a weak signal from overhead.** Measured
across all six windows, the knee angle carries 14 to 37 per cent of its
spectral energy at the rate the human counted. The projected leg length, the
hip-to-ankle distance divided by torso length, carries **54 to 75 per cent in
every window**, and its dominant frequency lands on half the counted rate in
five of six, which is exactly one stroke per leg per cycle. An angle between
two short vectors amplifies pixel noise; a single distance does not.

**Not changed yet, deliberately.** Swapping the signal makes bifin-c to -f far
better and bifin-a and -b far worse: peak-finding on the new signal picks up
sub-kick wiggles on the slower divers. The brief was a change that improves the
whole set without breaking the September pair, and this is not yet that change.
The fundamental frequency is right in all six; the peak counter is not tracking
it. That is the next piece of work, not a threshold to nudge.

## Known problems (4-11-2026)

1. **A long glide at the end lowers the finish ratio.** That is arithmetically
   right, a diver taking fewer strokes does have a lower rate, but "fades" is
   the wrong word for a diver who is gliding well. Read the finish ratio next
   to the glide figures, not alone.
2. **DNF and monofin have no counted windows yet.** Until they do, pulls and
   kicks in those disciplines are not tested, and neither is anything built on
   them. The monofin glide decision above rests on the shape of the discipline,
   not on data.
3. **Turns and laps are not tested** against any human count, so a lap table can
   be wrong even when the strokes in it are right.
4. **One counter, two windows, one discipline.** The whole tested claim rests on
   two bifin windows counted by one person.

## The report (4-11-2026)

`analyse.py` writes `output/<name>-report.html` beside the CSVs: one
self-contained page, no internet needed, opened automatically by
`analyse.command`. It shows the data quality verdict first, then per attempt
the timeline, the headline counts, the rates and the start / middle / end table.

**Every figure on that page carries one line of explanation and its trust label
from this file.** The report calculates nothing of its own; it reads the same
objects that write `attempts.csv` and draw the overlay, so the three cannot
disagree. The same holds for the coach panel in the overlay.

## Planned: filming from the side (proposal 1-11-2026, not built)

A wish on the roadmap: film either from above or from the side underwater, get the same data
either way, and get extra numbers from the side.

**Why the side.** A bifin or monofin kick moves the legs up and down. From above that
movement is almost invisible: a bent knee only shows as a slightly shorter leg. From
the side the knee angle and the size of the kick are directly visible, and those are
the faults coaches correct most often.

**Extra numbers from the side, per kick:**

| Number | Calculation | The fault it shows |
|---|---|---|
| Knee bend | the smallest knee angle during the kick | knees bending ("cycling") |
| Kick amplitude | how far the ankle travels from the body line, in torso lengths | kick too big or too small |
| Hip versus knee | how much of the movement comes from the hip angle against the knee angle | kicking from the knee instead of the hip |
| Head position | the angle ear to shoulder to hip | head lifted, streamline broken |

**What stays with the overhead view.** A fixed side camera sees only part of the lane,
perhaps 5 to 8 metres, so attempt-level numbers (duration, laps, turns, glide over the
whole dive) keep coming from above. The tool has to know which view it is looking at,
or it rejects a side clip because the diver is in frame only part of the time.

**What changes in the tool:** a choice between overhead and side view; the per-kick
numbers above as extra columns; handling a diver who swims in and out of frame; and
thresholds per view, because the 42 deg/s kick threshold was calibrated from above.

**Order, following the step-0 rule in `CONTRIBUTING.md`:**
1. Film one side-view clip underwater: square to the lane, at the diver's depth, a few
   metres away.
2. Run it overlay-only and check whether the skeleton stays on the legs (bubbles, blue
   light and one leg hiding behind the other are the risks).
3. If it holds: build, then a count test where the coach rates 20 kicks as "knee too
   bent: yes or no", and the threshold follows the coach.

Still open, for the coaches using this: which three faults they correct most, and in which
discipline most students train.
