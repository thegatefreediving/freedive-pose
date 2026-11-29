#!/usr/bin/env python3
"""Pose analysis for pool freediving videos.

Reads an overhead pool video, runs MediaPipe Pose over every frame, writes an
annotated mp4 and (unless --overlay-only) a CSV of detected pull / kick / turn
events plus a summary of glide times, strokes per lap and tempo.

Videos are personal data. This code uploads nothing and writes nothing outside
output/. MediaPipe underneath tries to send Google usage statistics, never
footage or landmarks; see the Privacy section of the README. See CONTRIBUTING.md.

Usage:
    python analyse.py videos/session.mp4 --overlay-only
    python analyse.py videos/session.mp4
"""

from __future__ import annotations

import argparse
import csv
import os
import shutil
import subprocess
import sys
import textwrap
import tempfile
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from scipy.signal import butter, filtfilt, find_peaks, savgol_filter

import report

# ---------------------------------------------------------------------------
# CONFIG - these are the knobs we expect to change once we have real pool
# footage. Everything below this block should stay untouched during tuning.
# ---------------------------------------------------------------------------

# -- Pose model ------------------------------------------------------------
# The MediaPipe wheels we can install here ship the Tasks API only, so there is
# no `model_complexity` argument any more. The model bundles map onto it
# directly: lite=0, full=1, heavy=2. We use heavy, as agreed: underwater
# footage is the hard case, so take the slow model.
# See requirements.txt for why the version is pinned where it is.
MODEL_VARIANT = "heavy"
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
    f"pose_landmarker_{MODEL_VARIANT}/float16/latest/"
    f"pose_landmarker_{MODEL_VARIANT}.task"
)
MODEL_PATH = Path(__file__).parent / "models" / f"pose_landmarker_{MODEL_VARIANT}.task"

# Kept deliberately low: a submerged diver through rippled water is exactly the
# case the model was not trained on. We would rather see a shaky skeleton and
# judge it than see nothing and conclude "no diver".
MIN_DETECTION_CONFIDENCE = 0.3
MIN_PRESENCE_CONFIDENCE = 0.3
MIN_TRACKING_CONFIDENCE = 0.3

# -- Step-0 gate -----------------------------------------------------------
# Below this detection rate on well-filmed footage, stop and reconsider the
# model. Do not tune the thresholds below on top of landmarks this bad.
MIN_DETECTION_RATE = 0.70
# A landmark under this visibility is treated as "not really seen".
VISIBILITY_FLOOR = 0.5

# -- Smoothing -------------------------------------------------------------
SMOOTH_WINDOW_FRAMES = 15  # Savitzky-Golay window (forced odd, clipped to length)
SMOOTH_POLYORDER = 2

# -- KICK: peaks in knee-extension angular velocity -------------------------
# Peaks are found per leg and then merged, so this works for both the symmetric
# DNF/monofin kick (both knees extend together, the two peaks merge into one)
# and an alternating bifin flutter (the peaks stay apart and are counted
# separately). Raise KICK_MERGE_S if a symmetric kick is being double-counted.
KICK_MIN_ANGULAR_VELOCITY = 42.0  # deg/s, peak height on the extension phase.
                                  # Calibrated against the first count test
                                  # (20-9, two bifin windows, human-counted):
                                  # 60 halved a relaxed flutter; 42 lands within
                                  # 10% on both swimmers. Recount before touching.
KICK_MIN_INTERVAL_S = 0.35        # no two kicks closer than this
KICK_MIN_PROMINENCE = 30.0        # deg/s above the surrounding signal
KICK_MERGE_S = 0.15               # two legs peaking within this = one kick

# -- PULL: wrist travel along the body axis --------------------------------
# Signal is the mean wrist position projected on the hip->shoulder axis,
# divided by torso length (so it is unitless and camera-distance proof).
# A pull ends when the hands arrive at the hips: a minimum of that signal.
PULL_MIN_PROMINENCE = 0.25        # torso lengths of travel in the cycle
PULL_MIN_INTERVAL_S = 0.60        # no two pulls closer than this
# A pull is a CYCLE: reach forward, then hands to the hips. Hands that merely sit
# at the hips while the body rolls with the kicks make minima too, and the count
# test (20-9) caught three of those, one at confidence 1.00. So a minimum only
# counts if the wrists actually came down from a reach shortly before it.
PULL_MIN_REACH_TRAVEL_TORSOS = 0.5  # required drop from the preceding reach
PULL_REACH_LOOKBACK_S = 2.0         # how far back the reach may lie

# A torso this far below the clip's median is a broken estimate rather than a
# distant diver, and every torso-normalised signal divides by it.
TORSO_MIN_SHARE_OF_MEDIAN = 0.35

# -- Camera motion ---------------------------------------------------------
# Handheld footage pans and rolls, which rotates the body axis in the image
# without the diver turning at all. We estimate the frame-to-frame rotation of
# the background with optical flow and subtract it before looking for turns.
# Set this off only to see how bad the raw signal is.
COMPENSATE_CAMERA_ROTATION = True
CAMERA_TRACK_WIDTH = 480          # frames are downscaled to this for tracking
CAMERA_MIN_FEATURES = 12          # below this we assume no reliable estimate

# A diver cannot teleport. A detection that lands far from the previous one is
# the model locking onto something else: a floor marking, a shadow (both seen on
# real footage, 19-9). Rejected frames count as undetected; a genuinely new
# position is believed once it stays put for TELEPORT_RECOVER_FRAMES frames.
TELEPORT_MAX_STEP_TORSOS = 0.35   # mid-hip movement per frame, in torso lengths;
                                  # real hips move ~0.06 torso/frame (measured 19-9)
TELEPORT_MAX_GAP_FRAMES = 5       # movement allowance stops growing past this gap
TELEPORT_RECOVER_FRAMES = 15      # consistent frames at a new spot before belief
TELEPORT_RECOVER_MOVE_TORSOS = 0.4  # and the new spot must have SWUM this far NET
                                    # (endpoint to endpoint, pool-relative): jitter
                                    # on a static object walks far but goes nowhere

# Freedivers swim head-first. Frame-to-frame continuity fixes individual
# head-for-feet swaps but keeps a systematic inversion (91.5% swaps on one real
# straight-overhead clip, 19-9), so the pool-relative motion of the hips decides
# which end leads. Camera translation is subtracted first: a filmer walking
# along with the diver makes the hips stand still in frame while the pool moves.
HEADING_MIN_SPEED_TORSOS = 0.02   # per frame; slower says nothing about heading
HEADING_MIN_EVIDENCE_S = 1.0      # need at least this much moving footage

# -- TURN: body axis rotating through the wall ------------------------------
TURN_ROTATION_WINDOW_S = 1.2      # window the rotation is measured over
TURN_MIN_ROTATION_DEG = 110.0     # rotation within that window to count as a turn
# How close two turns may be is not a number anyone can know in advance: it
# depends on the pool, the diver and how much lane the camera sees. It is
# derived per clip from how long the diver takes to cross the frame at their
# own pace. Be warned that this is a weak bound. On the footage so far the
# camera follows the diver and sees only three or four torso lengths of lane,
# which works out at under two seconds, so it admits candidates rather than
# settling them. What settles them is the reversal test below.
TURN_MIN_INTERVAL_FLOOR_S = 1.0   # never go below this, however fast the diver

# A turn reverses the direction of travel. That is what the word means, and it
# is what separates a turn from the body rolling or the axis estimate
# wobbling while the diver carries straight on. Measured pool-relative, so a
# camera that pans does not read as the diver moving.
TURN_TRAVEL_WINDOW_S = 3.0        # travel is measured over this, either side
TURN_MIN_TRAVEL_REVERSAL_DEG = 90.0   # below this the diver kept going
TURN_MIN_TRAVEL_TORSOS = 0.4      # less movement than this has no direction
# A rotation alone is not a wall turn. A real turn leaves the heading reversed
# and the diver swimming on; a diver surfacing rotates too, but pitches upright
# (the apparent torso collapses from above) and stops stroking. Candidates that
# rotate without persisting are wobble and are dropped; candidates that persist
# but pitch upright or stop swimming are labelled SURFACE, which never splits laps.
TURN_PERSIST_MIN_DEG = 120.0      # heading change that must remain afterwards
TURN_PERSIST_NEAR_S = 1.0         # persistence is measured between these two
TURN_PERSIST_FAR_S = 2.5          # offsets before and after the candidate
TURN_MIN_TORSO_SHARE = 0.6        # apparent torso under this share of the clip
                                  # median = the diver is pitching, not turning
TURN_STROKE_AFTER_S = 5.0         # a stroke must follow within this, or the
                                  # "turn" ended the swim

# -- Data quality thresholds ------------------------------------------------
# What separates a clip you can read attempt numbers off from one you cannot.
# Derived from the first two real test clips, so revisit them as more come in.
QUALITY_MAX_CAMERA_ROTATION = 45.0   # deg over the clip before we complain
QUALITY_MAX_FLIP_SHARE = 0.05        # share of frames with a head/feet swap
QUALITY_MIN_ATTEMPT_S = 20.0         # shorter, and start/middle/end mean little

# -- ATTEMPTS: the unit a coach actually thinks in --------------------------
# One clip can hold a warm-up, three attempts and a lot of standing at the wall.
# An attempt is a run of strokes with no long silence in it. The rest between
# attempts is far longer than any glide inside one, which is what separates them.
ATTEMPT_MAX_STROKE_GAP_S = 8.0    # silence longer than this ends the attempt
ATTEMPT_MIN_STROKES = 4           # fewer strokes than this is not an attempt
GLIDE_MIN_S = 0.8                 # a gap between strokes counts as glide above this

# -- KICK, the rhythm-aware counter (29-11-2026) ---------------------------
# Seen from overhead the knee barely bends in projection, so the knee angle
# carries only 14 to 37 per cent of its energy at the rate a person counts.
# The projected leg length (hip to ankle, over torso) carries 54 to 75 per
# cent in every counted window, so that is the signal.
#
# A flutter is antiphase by definition: one leg up while the other is down.
# Counting on the DIFFERENCE between the two legs therefore counts strokes and
# cancels anything both legs do together, which is body roll or a camera that
# moved, not a kick. Each extreme of that difference is one leg's stroke.
#
# Nothing here is a threshold per video or per diver. The rhythm comes from the
# signal's own autocorrelation and the two numbers below are expressed as
# fractions of it.
KICK_PERIOD_MIN_S = 0.40          # fastest plausible cycle, one leg
KICK_PERIOD_MAX_S = 3.00          # slowest plausible cycle, one leg
KICK_BAND_OCTAVE = 2.0            # band-pass one octave either side of it
KICK_OCTAVE_TOLERANCE = 0.80      # prefer the shorter period if it correlates
                                  # this nearly as well, so a two-stroke cycle
                                  # is not read as one slow stroke
# -- KICK, the symmetric kick (DNF, 29-11-2026) ----------------------------
# A no-fins kick is one breaststroke movement: the legs draw in together and
# drive out together, slowly and hugely. On an overhead view the mean leg
# length collapses and springs back, once per kick. Counting the SPEED of that
# draw-in rather than its depth is what separates a kick from tracking that
# drifts: a real tuck takes under a second, the drift seen on one window took
# seven for the same depth.
#
# The threshold is a multiple of the signal's own typical rate, so it carries
# across a diver who is bigger, nearer or filmed at another resolution.
KICK_TUCK_PROMINENCE_OF_RATE = 4.5
# A breaststroke kick cannot repeat within a second. Physiology, not a fit.
KICK_TUCK_MIN_INTERVAL_S = 1.0

# Is this an alternating kick at all? A flutter makes the legs differ more
# than they move together; a breaststroke or monofin kick moves them as one,
# and then the difference is noise and counting its extremes invents strokes.
# The comparison is between the two channels of the same signal, so it needs
# no absolute scale. Measured: bifin windows sit at 0.6 to 3.9, the counted
# DNF window at 0.14.
KICK_ALTERNATION_MIN_RATIO = 0.30

# A cycle holds exactly two strokes, so one cannot follow the last sooner than
# just over half a cycle. This is geometry, not a fitted number.
KICK_MIN_SPACING_OF_PERIOD = 0.55
# The one fitted constant: how far an extreme must stand out of the signal's
# own swing. Chosen on six counted bifin windows; see docs/metrics.md for how
# far that does and does not generalise.
KICK_PROMINENCE_OF_SWING = 0.55
# -- Disciplines -----------------------------------------------------------
# What a gap between strokes means depends on the discipline, so the report
# only ever shows the figure it can defend.
#
#   dnf      Stroke and glide: pull, kick, then a real glide. Glide share is
#            the number a coach wants.
#   bifins   Continuous flutter. A gap is the kick rhythm, not a glide. The
#            session of 18-10 read 74% glide while the diver kicked throughout,
#            which is the bug this distinction exists to prevent.
#   monofin  Continuous undulation, same shape as bifins. The real glides are
#            the push-off and the turns, and both fall outside an attempt,
#            which runs from the first stroke to the last.
#   unknown  We do not know which of the two it is, so no glide figure at all.
#
# The kick rhythm is a plain measurement rather than an interpretation, so it
# is shown for every discipline.
DISCIPLINES = ("dnf", "bifins", "monofin", "unknown")
GLIDE_DISCIPLINES = ("dnf",)
# Spellings used before 4-11-2026, still accepted so older commands and
# existing athlete histories keep working.
DISCIPLINE_ALIASES = {"dyn-bi": "bifins", "dyn": "monofin"}

# A phase cannot be more than fully occupied. If a share ever exceeds this, a
# calculation is wrong and the run stops instead of printing it.
SHARE_EPSILON = 1e-6

# A finish ratio divides by the start phase, so a start phase with one or two
# strokes of that kind produces a ratio that is noise wearing a decimal point.
FINISH_RATIO_MIN_STROKES = 3

# How an attempt is split for the start / middle / end comparison. A finish
# burst in a one-minute dive lasts ten to fifteen seconds, so an even third
# dilutes it with the steady swimming before it. Use (1/3, 1/3, 1/3) to go back
# to even thirds. The three numbers must add up to 1.
PHASE_SPLIT = (0.20, 0.60, 0.20)

# -- Athlete history -------------------------------------------------------
# One file per person, appended to over sessions, so improvement is visible
# rather than remembered. This is a personal data record by definition: the
# directory is gitignored, the label is whatever the coach picks locally, and
# the mapping from label to person never leaves this laptop.
ATHLETES_DIR = Path(__file__).parent / "athletes"

# -- Overlay ---------------------------------------------------------------
EVENT_FLASH_S = 0.45              # how long an event name stays on screen
COACH_LAP_CARD_S = 3.0            # a finished lap stays up this long after a turn
COACH_SUMMARY_CARD_S = 6.0        # the attempt summary after the last stroke
TIMELINE_HEIGHT_PX = 54
OUTPUT_CRF = 20                   # ffmpeg quality, lower is better

EVENT_COLOURS = {                 # BGR
    "PULL": (255, 190, 60),
    "KICK": (90, 220, 120),
    "TURN": (70, 130, 255),
    "SURFACE": (190, 190, 190),   # a rotation that ended the swim, not a lap
}

# ---------------------------------------------------------------------------
# Landmark indices (MediaPipe Pose, 33 points)
# ---------------------------------------------------------------------------

NOSE = 0
L_SHOULDER, R_SHOULDER = 11, 12
L_ELBOW, R_ELBOW = 13, 14
L_WRIST, R_WRIST = 15, 16
L_HIP, R_HIP = 23, 24
L_KNEE, R_KNEE = 25, 26
L_ANKLE, R_ANKLE = 27, 28

BODY_PARTS = {
    "head":      [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    "shoulders": [L_SHOULDER, R_SHOULDER],
    "elbows":    [L_ELBOW, R_ELBOW],
    "wrists":    [L_WRIST, R_WRIST],
    "hands":     [17, 18, 19, 20, 21, 22],
    "hips":      [L_HIP, R_HIP],
    "knees":     [L_KNEE, R_KNEE],
    "ankles":    [L_ANKLE, R_ANKLE],
    "feet":      [29, 30, 31, 32],
}

# Joints each signal actually leans on, used to score event confidence.
SIGNAL_JOINTS = {
    "KICK": [L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANKLE, R_ANKLE],
    "PULL": [L_SHOULDER, R_SHOULDER, L_WRIST, R_WRIST, L_HIP, R_HIP],
    "TURN": [L_SHOULDER, R_SHOULDER, L_HIP, R_HIP],
    "SURFACE": [L_SHOULDER, R_SHOULDER, L_HIP, R_HIP],
}


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------

def ffmpeg_install_hint() -> str:
    """The one command that installs ffmpeg on this machine.

    On Windows the package is named exactly: both Gyan.FFmpeg and BtbN.FFmpeg
    are in the winget repository under the name FFmpeg, and a bare
    "winget install ffmpeg" can stop to ask which one was meant.
    """
    if sys.platform == "darwin":
        return "brew install ffmpeg   (Homebrew first, from brew.sh)"
    if sys.platform.startswith("win"):
        return ("winget install --id Gyan.FFmpeg -e   "
                "(then open a new terminal so it is found)")
    return "your package manager, for example: sudo apt install ffmpeg"


def find_ffmpeg() -> str | None:
    """Return the ffmpeg binary, or None. We encode without it if we must."""
    return shutil.which("ffmpeg")


def ensure_model() -> Path:
    """Download the pose model bundle once. It is gitignored, it is not our code.

    This is the only time the tool itself needs the internet. Without it the
    first run used to stop on a bare urllib traceback, which tells a coach
    nothing about what to do next.
    """
    if MODEL_PATH.exists():
        return MODEL_PATH
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f"Pose model not found, downloading {MODEL_VARIANT} bundle (~30MB) ...")
    tmp = MODEL_PATH.with_suffix(".task.part")
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
    except (OSError, ValueError) as error:
        # URLError, a timeout and a refused connection are all OSErrors.
        # A half-written file would otherwise be mistaken for a model next time.
        tmp.unlink(missing_ok=True)
        sys.exit(
            "\nCould not download the pose model.\n\n"
            "The tool needs it once, on its first run: one file of about 30 MB.\n"
            "After that it never needs the internet again.\n\n"
            "Check that this computer is online and try again. If you are behind\n"
            "a firewall, it must be allowed to reach storage.googleapis.com.\n\n"
            f"(The underlying error was: {error})")
    tmp.rename(MODEL_PATH)
    print(f"  saved to {MODEL_PATH}")
    return MODEL_PATH


# ---------------------------------------------------------------------------
# Pass 1: landmarks
# ---------------------------------------------------------------------------

@dataclass
class Track:
    """Per-frame landmark data for one video."""
    xy: np.ndarray          # (T, 33, 2) pixel coords, gaps linearly interpolated
    visibility: np.ndarray  # (T, 33) 0..1, zero on frames with no detection
    detected: np.ndarray    # (T,) bool
    camera_angle: np.ndarray  # (T,) deg, cumulative rotation of the camera
    camera_step: np.ndarray   # (T, 2) px, per-frame translation of the background
    fps: float
    width: int
    height: int
    start_frame: int = 0    # offset into the source video, for --from

    @property
    def n_frames(self) -> int:
        return len(self.detected)

    @property
    def detection_rate(self) -> float:
        return float(self.detected.mean()) if self.n_frames else 0.0

    def times(self) -> np.ndarray:
        return (np.arange(self.n_frames) + self.start_frame) / self.fps

    def time_of(self, frame: int) -> float:
        """Timestamp in the SOURCE video, so a fragment's numbers still line up
        with the footage a coach scrubs through."""
        return (frame + self.start_frame) / self.fps


def _landmark_value(lm, attr: str) -> float:
    value = getattr(lm, attr, None)
    return float(value) if value is not None else 0.0


def extract_track(video_path: Path, from_s: float | None = None,
                  to_s: float | None = None) -> Track:
    """Run MediaPipe Pose over every frame in the window. This is the slow pass."""
    from mediapipe.tasks.python import BaseOptions
    from mediapipe.tasks.python.vision import (
        PoseLandmarker,
        PoseLandmarkerOptions,
        RunningMode,
    )
    import mediapipe as mp

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        sys.exit(f"Could not open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0

    start_frame = int(round((from_s or 0.0) * fps))
    end_frame = int(round(to_s * fps)) if to_s is not None else None
    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    if end_frame is not None:
        total = max(0, end_frame - start_frame)
    elif total:
        total = max(0, total - start_frame)

    options = PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(ensure_model())),
        running_mode=RunningMode.VIDEO,
        num_poses=1,
        min_pose_detection_confidence=MIN_DETECTION_CONFIDENCE,
        min_pose_presence_confidence=MIN_PRESENCE_CONFIDENCE,
        min_tracking_confidence=MIN_TRACKING_CONFIDENCE,
    )

    xy_rows: list[np.ndarray] = []
    vis_rows: list[np.ndarray] = []
    detected: list[bool] = []
    camera_steps: list[tuple[float, float, float]] = []
    camera = _CameraRotationEstimator(width) if COMPENSATE_CAMERA_ROTATION else None

    window = ""
    if start_frame or end_frame is not None:
        stop = f"{end_frame / fps:.1f}s" if end_frame is not None else "end"
        window = f", window {start_frame / fps:.1f}s to {stop}"
    print(f"Reading {video_path.name}: {width}x{height}, {fps:.2f} fps"
          + (f", {total} frames" if total else "") + window)

    with PoseLandmarker.create_from_options(options) as landmarker:
        index = 0
        while True:
            if end_frame is not None and start_frame + index >= end_frame:
                break
            ok, frame = cap.read()
            if not ok:
                break
            camera_steps.append(camera.update(frame) if camera else (0.0, 0.0, 0.0))
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            timestamp_ms = int(index * 1000.0 / fps)
            result = landmarker.detect_for_video(image, timestamp_ms)

            if result.pose_landmarks:
                lms = result.pose_landmarks[0]
                xy_rows.append(np.array(
                    [[lm.x * width, lm.y * height] for lm in lms], dtype=np.float64))
                vis_rows.append(np.array(
                    [max(_landmark_value(lm, "visibility"),
                         _landmark_value(lm, "presence")) for lm in lms],
                    dtype=np.float64))
                detected.append(True)
            else:
                xy_rows.append(np.full((33, 2), np.nan))
                vis_rows.append(np.zeros(33))
                detected.append(False)

            index += 1
            if index % 100 == 0:
                suffix = f"/{total}" if total else ""
                print(f"  frame {index}{suffix} ...", end="\r", flush=True)
    cap.release()
    print(" " * 40, end="\r")

    if not detected:
        sys.exit(f"No frames read from {video_path}")

    xy = np.array(xy_rows)
    visibility = np.array(vis_rows)
    detected_arr = np.array(detected)
    steps = np.array(camera_steps)
    detected_arr, teleports = _reject_teleports(xy, detected_arr, steps[:, 1:])
    if teleports:
        visibility[~detected_arr] = 0.0
        print(f"  rejected {teleports} detections that jumped away from the diver "
              "(the model locking onto a floor marking or shadow)")
    xy = _interpolate_gaps(xy, detected_arr)
    return Track(xy=xy, visibility=visibility,
                 detected=detected_arr,
                 camera_angle=np.cumsum(steps[:, 0]),
                 camera_step=steps[:, 1:],
                 fps=fps, width=width, height=height, start_frame=start_frame)


def _reject_teleports(xy: np.ndarray, detected: np.ndarray,
                      camera_step: np.ndarray) -> tuple[np.ndarray, int]:
    """Mark detections that jump implausibly far from the previous one as
    undetected. A swimming diver moves well under a torso length per frame; a
    landing on a floor marking arrives in one jump.

    All positions are pool-relative (the background's own translation is taken
    back out), so a panning or walking camera does not read as movement. A jump
    is believed as a genuine re-acquisition only when the new spot has both
    lasted TELEPORT_RECOVER_FRAMES frames and SWUM at least
    TELEPORT_RECOVER_MOVE_TORSOS pool-relative: a diver picked up elsewhere
    moves; a floor marking never does, however long the model stares at it.

    Distances are measured against the median torso over the whole clip, so one
    bad detection cannot set the scale for the rest of it."""
    out = detected.copy()
    mid_hip = (xy[:, L_HIP] + xy[:, R_HIP]) / 2.0
    mid_shoulder = (xy[:, L_SHOULDER] + xy[:, R_SHOULDER]) / 2.0
    torso = np.linalg.norm(mid_shoulder - mid_hip, axis=1)
    pos = mid_hip - np.cumsum(camera_step, axis=0)

    # The scale reference is the median torso over the clip, not the anchor's
    # own. Taking it from one frame let a single bogus detection set the scale
    # for everything after it: a stray 11px "diver" shrank the allowed step to
    # under 4px, so every real detection then read as a teleport and the
    # recovery run could never stay consistent either. 588 of 600 frames were
    # thrown away that way on a window that tracked at 99% inside a full run.
    # A median cannot be moved by the outlier it is there to survive.
    usable = torso[detected & np.isfinite(torso)]
    usable = usable[usable > 1.0]
    ref_torso = float(np.median(usable)) if len(usable) else 60.0
    step_cap = TELEPORT_MAX_STEP_TORSOS * ref_torso

    last = None
    pending: list[int] = []
    rejected = 0
    for i in np.where(detected)[0]:
        if np.isnan(pos[i]).any():
            out[i] = False
            continue
        if last is None:
            last = i
            continue
        allowed = step_cap * min(i - last, TELEPORT_MAX_GAP_FRAMES)
        if float(np.linalg.norm(pos[i] - pos[last])) <= allowed:
            last = i
            pending = []
            continue
        # A jump. Track the run at the new spot and see if it behaves like a diver.
        if pending and float(np.linalg.norm(pos[i] - pos[pending[-1]])) <= (
                step_cap * min(i - pending[-1], TELEPORT_MAX_GAP_FRAMES)):
            pending.append(i)
            net = float(np.linalg.norm(pos[pending[-1]] - pos[pending[0]]))
            if (len(pending) >= TELEPORT_RECOVER_FRAMES
                    and net >= TELEPORT_RECOVER_MOVE_TORSOS * ref_torso):
                last = i  # believe the new position; the run-up stays rejected
                pending = []
                continue
        else:
            pending = [i]
        out[i] = False
        rejected += 1
    return out, rejected


class _CameraRotationEstimator:
    """Frame-to-frame rotation (degrees) and translation (full-res pixels) of
    the background.

    Features are tracked with sparse optical flow and fitted with a RANSAC
    similarity transform. The diver is a small part of the frame, so the
    dominant motion RANSAC finds is the camera, not the swimmer. The
    translation matters for the heading prior: subtracting it turns hip motion
    in the frame into motion relative to the pool, which still works when the
    filmer walks along with the diver.
    """

    def __init__(self, width: int):
        self.scale = min(1.0, CAMERA_TRACK_WIDTH / max(1, width))
        self.previous: np.ndarray | None = None

    def update(self, frame: np.ndarray) -> tuple[float, float, float]:
        small = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self.scale < 1.0:
            small = cv2.resize(small, None, fx=self.scale, fy=self.scale)
        step = (0.0, 0.0, 0.0)
        if self.previous is not None:
            step = self._motion(self.previous, small)
        self.previous = small
        return step

    def _motion(self, previous: np.ndarray, current: np.ndarray) -> tuple[float, float, float]:
        points = cv2.goodFeaturesToTrack(previous, maxCorners=300,
                                         qualityLevel=0.01, minDistance=8)
        if points is None or len(points) < CAMERA_MIN_FEATURES:
            return 0.0, 0.0, 0.0
        moved, status, _ = cv2.calcOpticalFlowPyrLK(previous, current, points, None)
        if moved is None:
            return 0.0, 0.0, 0.0
        keep = status.ravel() == 1
        if keep.sum() < CAMERA_MIN_FEATURES:
            return 0.0, 0.0, 0.0
        matrix, _ = cv2.estimateAffinePartial2D(points[keep], moved[keep],
                                                method=cv2.RANSAC,
                                                ransacReprojThreshold=3.0)
        if matrix is None:
            return 0.0, 0.0, 0.0
        angle = float(np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0])))
        return angle, float(matrix[0, 2] / self.scale), float(matrix[1, 2] / self.scale)


def _interpolate_gaps(xy: np.ndarray, detected: np.ndarray) -> np.ndarray:
    """Fill frames without a detection by linear interpolation.

    This keeps the derivative signals from spiking at every gap. Events landing
    inside a gap are penalised later via the detection-density confidence term,
    so interpolated stretches cannot quietly become "detected" strokes.
    """
    if not detected.any():
        return np.zeros_like(xy)
    frames = np.arange(len(detected))
    good = np.where(detected)[0]
    out = xy.copy()
    for joint in range(xy.shape[1]):
        for axis in range(xy.shape[2]):
            out[:, joint, axis] = np.interp(frames, good, xy[good, joint, axis])
    return out


# ---------------------------------------------------------------------------
# The step-0 tracking report
# ---------------------------------------------------------------------------

def print_tracking_report(track: Track, video_path: Path) -> bool:
    """Print the step-0 verdict. Returns True if the footage passes the gate."""
    rate = track.detection_rate
    duration = track.n_frames / track.fps

    print()
    print("=" * 62)
    print(f"TRACKING REPORT  -  {video_path.name}")
    print("=" * 62)
    print(f"  frames                 {track.n_frames} ({duration:.1f}s @ {track.fps:.2f} fps)")
    print(f"  frames with detection  {int(track.detected.sum())} ({rate * 100:.1f}%)")

    if track.detected.any():
        seen = track.visibility[track.detected]
        print()
        print("  mean landmark visibility per body part (detected frames only):")
        for part, indices in BODY_PARTS.items():
            mean_vis = float(seen[:, indices].mean())
            usable = float((seen[:, indices] >= VISIBILITY_FLOOR).mean())
            bar = "#" * int(round(mean_vis * 24))
            print(f"    {part:<10} {mean_vis:5.2f} {bar:<24} "
                  f"{usable * 100:5.1f}% above {VISIBILITY_FLOOR}")

        if float(seen.mean()) > 0.98:
            print()
            print("  NOTE: visibility is saturated at ~1.00 across the board. MediaPipe")
            print("        reports how sure it is, not whether it is right, and on this")
            print("        footage it is sure about everything. Treat the per-part")
            print("        numbers above as uninformative here and judge by eye.")

        if COMPENSATE_CAMERA_ROTATION:
            swing = float(np.ptp(track.camera_angle))
            print()
            print(f"  camera rotation over the clip  {swing:.0f} deg "
                  f"(compensated before turn detection)")
            if swing > 45.0:
                print("        The camera moved a lot. Compensation helps, but a still")
                print("        camera would make every number here more trustworthy.")

        gaps = _longest_gap(track.detected)
        print()
        print(f"  longest stretch without detection  {gaps / track.fps:.1f}s ({gaps} frames)")

    passed = rate >= MIN_DETECTION_RATE
    print()
    if passed:
        print(f"  VERDICT: {rate * 100:.1f}% detection is at or above the "
              f"{MIN_DETECTION_RATE * 100:.0f}% gate.")
        print("  Event detection is worth running on this footage. Still check the")
        print("  overlay by eye: a skeleton can be present and wrong.")
    else:
        print(f"  VERDICT: {rate * 100:.1f}% detection is BELOW the "
              f"{MIN_DETECTION_RATE * 100:.0f}% gate.")
        print("  If this is well-filmed footage (overhead, calm water, dark suit on a")
        print("  light floor), stop here and reconsider the model. Do not tune event")
        print("  thresholds on landmarks this thin.")
    print("=" * 62)
    print()
    return passed


def _longest_gap(detected: np.ndarray) -> int:
    longest = current = 0
    for value in detected:
        current = 0 if value else current + 1
        longest = max(longest, current)
    return longest


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------

def _smooth(signal: np.ndarray, fps: float) -> np.ndarray:
    window = min(SMOOTH_WINDOW_FRAMES, len(signal))
    if window % 2 == 0:
        window -= 1
    if window <= SMOOTH_POLYORDER:
        return signal
    return savgol_filter(signal, window, SMOOTH_POLYORDER)


def _angle_deg(a: np.ndarray, vertex: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Angle at `vertex` between the two limb segments, per frame, in degrees."""
    v1, v2 = a - vertex, b - vertex
    n1 = np.linalg.norm(v1, axis=1)
    n2 = np.linalg.norm(v2, axis=1)
    denom = np.where((n1 * n2) == 0, np.nan, n1 * n2)
    cosine = np.clip((v1 * v2).sum(axis=1) / denom, -1.0, 1.0)
    return np.degrees(np.arccos(cosine))


def _fill_nan(signal: np.ndarray) -> np.ndarray:
    bad = np.isnan(signal)
    if bad.all():
        return np.zeros_like(signal)
    if bad.any():
        index = np.arange(len(signal))
        signal = signal.copy()
        signal[bad] = np.interp(index[bad], index[~bad], signal[~bad])
    return signal


def _resolve_axis_flips(axis_unit: np.ndarray) -> tuple[np.ndarray, int]:
    """Undo 180-degree body-axis flips and report how many there were.

    On a streamlined diver seen from above, MediaPipe intermittently swaps which
    end is the head, which flips the hip-to-shoulder axis between one frame and
    the next. A diver cannot rotate 180 degrees in 33 milliseconds; a real turn
    takes about a second, so it never reverses against the previous frame.
    Anything that does is the model changing its mind, not the diver moving.

    Left uncorrected, np.unwrap reads every flip as a continuous half rotation,
    the turn signal sits permanently above its threshold, and the pull signal
    changes sign with it.
    """
    out = axis_unit.copy()
    flips = 0
    for index in range(1, len(out)):
        previous, current = out[index - 1], out[index]
        if np.isnan(previous).any() or np.isnan(current).any():
            continue
        if float(previous @ current) < 0.0:
            out[index] = -current
            flips += 1
    return out, flips


@dataclass
class Signals:
    knee_angle: np.ndarray        # deg, mean of both knees
    knee_velocity: np.ndarray     # deg/s, mean of both legs, positive = extending
    knee_velocity_legs: dict      # deg/s per leg, "left" and "right"
    wrist_axial: np.ndarray       # torso lengths, hands ahead of hips = positive
    axis_angle: np.ndarray        # deg, unwrapped body axis heading
    axis_rotation: np.ndarray     # deg, rotation over TURN_ROTATION_WINDOW_S
    axis_flips: int               # 180-degree head/feet swaps undone
    heading_flipped: bool         # whole axis inverted by the swim-direction prior
    heading_agreement: float      # share of moving frames that agreed with the axis
    leg_length: dict              # torso lengths, hip to ankle, per leg
    leg_difference: np.ndarray    # left minus right: the flutter, without the
                                  # part both legs do together


def compute_signals(track: Track) -> Signals:
    xy, fps = track.xy, track.fps

    mid_hip = (xy[:, L_HIP] + xy[:, R_HIP]) / 2.0
    mid_shoulder = (xy[:, L_SHOULDER] + xy[:, R_SHOULDER]) / 2.0

    # Knee angle: hip-knee-ankle, averaged over both legs. A DNF kick is
    # symmetric, so the mean gives one clean peak per kick instead of two.
    left = _smooth(_fill_nan(_angle_deg(xy[:, L_HIP], xy[:, L_KNEE], xy[:, L_ANKLE])), fps)
    right = _smooth(_fill_nan(_angle_deg(xy[:, R_HIP], xy[:, R_KNEE], xy[:, R_ANKLE])), fps)
    knee_angle = (left + right) / 2.0
    knee_velocity = np.gradient(knee_angle) * fps
    knee_velocity_legs = {"left": np.gradient(left) * fps,
                          "right": np.gradient(right) * fps}

    # Body axis: hips to shoulders. Torso length normalises everything else,
    # so the signals do not change when the camera sits higher or lower.
    axis_vec = mid_shoulder - mid_hip
    torso_len = np.linalg.norm(axis_vec, axis=1)
    # Everything below is divided by the torso, so a frame where the torso
    # estimate collapses does not give a slightly wrong number, it gives an
    # enormous one: one frame of a counted window produced a leg length of 33
    # torso lengths and swamped the whole signal. A torso far below the clip's
    # own median is not a small diver, it is a broken estimate, so those frames
    # are dropped and interpolated like any other gap.
    plausible = torso_len[np.isfinite(torso_len) & (torso_len > 1.0)]
    floor = (TORSO_MIN_SHARE_OF_MEDIAN * float(np.median(plausible))
             if len(plausible) else 1.0)
    safe_len = np.where(torso_len < max(floor, 1e-6), np.nan, torso_len)
    axis_unit = axis_vec / safe_len[:, None]
    # Do this before anything else uses the axis: an unresolved flip inverts the
    # pull signal as well as inventing turns.
    axis_unit, axis_flips = _resolve_axis_flips(axis_unit)

    # Continuity keeps the axis CONSISTENT but can keep it consistently wrong:
    # on straight-overhead footage the model may call the feet the head for the
    # whole clip. Freedivers swim head-first, so the hips' motion relative to
    # the pool (camera translation subtracted) decides the global sign.
    heading_flipped = False
    heading_agreement = float("nan")
    step = np.gradient(mid_hip, axis=0) - track.camera_step
    speed = np.linalg.norm(step, axis=1)
    floor = HEADING_MIN_SPEED_TORSOS * np.nanmedian(safe_len)
    moving = (speed > floor) & np.isfinite(axis_unit).all(axis=1) & np.isfinite(step).all(axis=1)
    if np.isfinite(floor) and moving.sum() >= HEADING_MIN_EVIDENCE_S * fps:
        along = (step[moving] * axis_unit[moving]).sum(axis=1)
        heading_agreement = float((along > 0).mean())
        if np.median(along) < 0.0:
            axis_unit = -axis_unit
            heading_flipped = True
            heading_agreement = 1.0 - heading_agreement

    # Wrist travel along that axis: overhead reach is a large positive value,
    # hands arriving at the hips is near zero. One full cycle is one pull.
    mid_wrist = (xy[:, L_WRIST] + xy[:, R_WRIST]) / 2.0
    wrist_rel = mid_wrist - mid_hip
    wrist_axial = (wrist_rel * axis_unit).sum(axis=1) / safe_len
    wrist_axial = _smooth(_fill_nan(wrist_axial), fps)

    # Heading of the body axis, unwrapped so a turn reads as a continuous
    # rotation instead of a jump from +179 to -179 degrees.
    raw_angle = np.arctan2(axis_unit[:, 1], axis_unit[:, 0])
    raw_angle = _fill_nan(raw_angle)
    axis_angle = np.degrees(np.unwrap(raw_angle))
    # Take the camera's own rotation back out, otherwise a pan across the pool
    # reads as the diver spinning and the clip sprouts turns that never happened.
    axis_angle = axis_angle - track.camera_angle
    axis_angle = _smooth(axis_angle, fps)

    window = max(1, int(round(TURN_ROTATION_WINDOW_S * fps)))
    padded = np.pad(axis_angle, (window, window), mode="edge")
    axis_rotation = padded[2 * window:] - padded[:-2 * window]

    # Projected leg length. A leg swinging out of the camera plane foreshortens,
    # which is the clearest trace a kick leaves in an overhead view.
    leg_length = {}
    for name, hip, ankle in (("left", L_HIP, L_ANKLE), ("right", R_HIP, R_ANKLE)):
        leg_length[name] = _fill_nan(
            np.linalg.norm(xy[:, ankle] - xy[:, hip], axis=1) / safe_len)
    leg_difference = leg_length["left"] - leg_length["right"]

    return Signals(leg_length=leg_length, leg_difference=leg_difference,
                   knee_angle=knee_angle, knee_velocity=knee_velocity,
                   knee_velocity_legs=knee_velocity_legs,
                   wrist_axial=wrist_axial, axis_angle=axis_angle,
                   axis_rotation=axis_rotation, axis_flips=axis_flips,
                   heading_flipped=heading_flipped,
                   heading_agreement=heading_agreement)


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@dataclass
class Event:
    frame: int
    time_s: float
    kind: str
    confidence: float
    # How long the movement itself took, measured from the signal. A stroke
    # is not an instant: without this the gaps between strokes add up to the
    # whole attempt and a DNF dive reads as 99% glide.
    duration_s: float = 0.0

    @property
    def start_s(self) -> float:
        return self.time_s - self.duration_s / 2.0

    @property
    def end_s(self) -> float:
        return self.time_s + self.duration_s / 2.0


def _detection_density(track: Track, frame: int, half_window_s: float = 0.25) -> float:
    """Share of really-detected frames around an event. Keeps interpolated
    stretches from silently producing strokes."""
    half = max(1, int(round(half_window_s * track.fps)))
    lo, hi = max(0, frame - half), min(track.n_frames, frame + half + 1)
    return float(track.detected[lo:hi].mean())


def _joint_visibility(track: Track, frame: int, kind: str) -> float:
    joints = SIGNAL_JOINTS[kind]
    half = max(1, int(round(0.25 * track.fps)))
    lo, hi = max(0, frame - half), min(track.n_frames, frame + half + 1)
    return float(track.visibility[lo:hi][:, joints].mean())


def _confidence(track: Track, frame: int, kind: str, strength: float) -> float:
    """Heuristic, not a probability: how strong the peak was, discounted by how
    well we actually saw the joints that signal depends on."""
    strength = float(np.clip(strength, 0.0, 1.0))
    quality = _joint_visibility(track, frame, kind) * _detection_density(track, frame)
    return round(float(np.clip(0.4 * strength + 0.6 * quality, 0.0, 1.0)), 3)


def _kick_period(signals: list[np.ndarray], fps: float) -> float | None:
    """Seconds per cycle for one leg, taken from the signal's own rhythm.

    Three things an autocorrelation needs before it can be believed. The
    signal smoothed first, or frame-to-frame jitter wins at the shortest lag.
    The search started after the first trough, or the shoulder at lag zero
    wins. And an octave check, because a clean oscillation correlates with
    itself just as well at twice its period, which would halve every count.
    """
    total = None
    for raw in signals:
        x = _smooth(np.asarray(raw, dtype=float), fps)
        x = x - x.mean()
        if not np.any(np.abs(x) > 1e-12):
            continue
        acf = np.correlate(x, x, mode="full")[len(x) - 1:]
        if acf[0] <= 0:
            continue
        total = acf / acf[0] if total is None else total + acf / acf[0]
    if total is None or len(total) < 3:
        return None

    lags = np.arange(len(total)) / fps
    falling = np.diff(total) < 0
    rising = np.where(~falling[:-1] & ~falling[1:])[0]
    start = int(rising[0]) + 1 if len(rising) else 1
    floor = max(KICK_PERIOD_MIN_S, lags[min(start, len(lags) - 1)])
    band = (lags >= floor) & (lags <= KICK_PERIOD_MAX_S)
    if not band.any():
        band = (lags >= KICK_PERIOD_MIN_S) & (lags <= KICK_PERIOD_MAX_S)
    if not band.any():
        return None
    best = int(np.where(band)[0][int(np.argmax(total[np.where(band)[0]]))])

    while True:
        half = best // 2
        if half < start or lags[half] < KICK_PERIOD_MIN_S:
            break
        lo = max(half - 2, 0)
        window = total[lo:half + 3]
        if len(window) and window.max() >= KICK_OCTAVE_TOLERANCE * total[best]:
            best = lo + int(np.argmax(window))
        else:
            break
    return float(lags[best])


def _bandpass(signal: np.ndarray, fps: float, low: float, high: float) -> np.ndarray:
    nyquist = fps / 2.0
    low = max(low / nyquist, 1e-3)
    high = min(high / nyquist, 0.98)
    centred = signal - np.mean(signal)
    if high <= low:
        return centred
    b, a = butter(2, [low, high], btype="band")
    return filtfilt(b, a, centred)


def _band_swing(signal: np.ndarray, fps: float) -> tuple[float, float | None]:
    """The signal's own period, and how far it swings inside that band."""
    period = _kick_period([signal], fps)
    if period is None:
        return 0.0, None
    f0 = 1.0 / period
    filtered = _bandpass(signal, fps, f0 / KICK_BAND_OCTAVE, f0 * KICK_BAND_OCTAVE)
    return float(np.percentile(np.abs(filtered), 75)), period


def _alternates(signals: "Signals", fps: float) -> bool:
    """Do the legs take turns, or move as one?

    A flutter makes them differ more than they move together. A breaststroke
    or monofin kick moves them as one: the difference is then noise, and
    counting the extremes of noise invents strokes. The first counted DNF
    window read 49 kicks that way against a human count of 3.

    Both sides of the comparison are channels of the same signal, so no
    absolute scale is needed and nothing here is set per video or per diver.
    """
    common = (signals.leg_length["left"] + signals.leg_length["right"]) / 2.0
    apart, _ = _band_swing(signals.leg_difference, fps)
    together, _ = _band_swing(common, fps)
    if together <= 0:
        return apart > 0
    return apart / together >= KICK_ALTERNATION_MIN_RATIO


def _alternating_kicks(track: Track, signals: "Signals") -> list[tuple[int, float]]:
    """Each extreme of the difference between the legs is one leg's stroke."""
    if not _alternates(signals, track.fps):
        return []
    period = _kick_period([signals.leg_difference], track.fps)
    if period is None:
        return []
    f0 = 1.0 / period
    filtered = _bandpass(signals.leg_difference, track.fps,
                         f0 / KICK_BAND_OCTAVE, f0 * KICK_BAND_OCTAVE)
    swing = float(np.percentile(np.abs(filtered), 75))
    if swing <= 0:
        return []
    spacing = max(1, int(round(KICK_MIN_SPACING_OF_PERIOD * period * track.fps)))
    found: list[tuple[int, float, float]] = []
    for polarity in (filtered, -filtered):
        peaks, props = find_peaks(polarity,
                                  prominence=KICK_PROMINENCE_OF_SWING * swing,
                                  distance=spacing)
        # A cycle holds one stroke per leg, so a stroke occupies about half
        # of it. Taken from the rhythm rather than measured, because the
        # difference signal has no resting shape to measure an excursion
        # against. Glide is not reported in a fin discipline anyway.
        found.extend((int(p), float(h), period / 2.0)
                     for p, h in zip(peaks, props["prominences"]))
    return sorted(found)


def _kick_swing(signals: "Signals", fps: float, alternating: bool) -> float:
    """The typical size of whichever signal the kicks were counted on, so a
    confidence means the same thing on both routes."""
    if alternating:
        swing, _ = _band_swing(signals.leg_difference, fps)
        return max(swing * 3.0, 1e-9)
    common = (signals.leg_length["left"] + signals.leg_length["right"]) / 2.0
    rate = np.abs(np.gradient(_smooth(common, fps)) * fps)
    return max(float(np.percentile(rate, 75)) * 3.0, 1e-9)


def _symmetric_kicks(track: Track, signals: "Signals") -> list[tuple[int, float]]:
    """One breaststroke kick is one fast draw-in of both legs together."""
    common = _smooth((signals.leg_length["left"]
                      + signals.leg_length["right"]) / 2.0, track.fps)
    # Positive where the legs are shortening, which is the tuck.
    rate = -np.gradient(common) * track.fps
    typical = float(np.percentile(np.abs(rate), 75))
    if typical <= 0:
        return []
    peaks, props = find_peaks(
        rate,
        prominence=KICK_TUCK_PROMINENCE_OF_RATE * typical,
        distance=max(1, int(round(KICK_TUCK_MIN_INTERVAL_S * track.fps))))
    # The kick is found in the rate of shortening but measured on the length
    # itself: it lasts as long as the legs stay drawn up out of their straight
    # resting shape. The straight shape is the signal's own upper plateau.
    rest = float(np.percentile(common, 75))
    out = []
    for p, h in zip(peaks, props["prominences"]):
        # The rate peaks while the legs are still drawing in, so the shortest
        # point comes a moment later; measure the excursion from there.
        window = common[int(p):min(len(common),
                                   int(p) + int(round(2.0 * track.fps))) + 1]
        bottom = int(p) + (int(np.argmin(window)) if len(window) else 0)
        out.append((int(p), float(h),
                    _excursion_seconds(common, bottom, track.fps, rest)))
    return sorted(out)


def _min_lap_seconds(track: Track, torso_med: float,
                     pool_pos: np.ndarray) -> float:
    """How long the diver takes to cross the frame, at their own pace.

    A lap cannot be shorter than the time to cross what the camera can see,
    which is the only distance in the footage the tool actually knows. Both
    halves come from the clip: the frame measured in the diver's own torso
    lengths, and the speed from their pool-relative track.
    """
    if not np.isfinite(torso_med) or torso_med <= 1.0:
        return TURN_MIN_INTERVAL_FLOOR_S
    steps = np.linalg.norm(np.diff(pool_pos, axis=0), axis=1) * track.fps
    steps = steps[np.isfinite(steps)]
    if not len(steps):
        return TURN_MIN_INTERVAL_FLOOR_S
    speed = float(np.percentile(steps, 75))
    if speed <= 0:
        return TURN_MIN_INTERVAL_FLOOR_S
    across = min(track.width, track.height) / torso_med
    return max(across / speed, TURN_MIN_INTERVAL_FLOOR_S)


def _travel_reversal(pool_pos: np.ndarray, frame: int,
                     fps: float) -> float | None:
    """Degrees between the direction of travel before and after a candidate.

    None when the diver barely moved on one side, where a direction does not
    exist to compare.
    """
    window = max(1, int(round(TURN_TRAVEL_WINDOW_S * fps)))
    before = pool_pos[max(0, frame - window):frame + 1]
    after = pool_pos[frame:min(len(pool_pos), frame + window + 1)]
    if len(before) < 2 or len(after) < 2:
        return None
    vb = before[-1] - before[0]
    va = after[-1] - after[0]
    nb, na = float(np.linalg.norm(vb)), float(np.linalg.norm(va))
    if nb < TURN_MIN_TRAVEL_TORSOS or na < TURN_MIN_TRAVEL_TORSOS:
        return None
    cosine = float(np.clip(vb @ va / (nb * na), -1.0, 1.0))
    return float(np.degrees(np.arccos(cosine)))


def _excursion_seconds(signal: np.ndarray, frame: int, fps: float,
                       rest: float) -> float:
    """How long the signal stays more than halfway out to its extreme.

    A stroke has a resting shape and a working shape: in no fins the legs are
    straight through the glide and drawn up through the kick, and the arms sit
    at full reach through the glide and travel through the pull. The movement
    lasts as long as the signal is displaced past the midpoint between the
    two, which is a level crossing and nothing more.

    This replaces measuring the width of a peak in a derivative, which on a
    signal with a wandering baseline gave a breaststroke kick a length of
    8.7 seconds. The stroke lengths then added up to 43.7 seconds inside a
    27.9 second attempt, which is its own proof that the measurement was wrong.
    """
    if frame < 0 or frame >= len(signal):
        return 0.0
    extreme = float(signal[frame])
    if not np.isfinite(extreme) or not np.isfinite(rest):
        return 0.0
    level = (rest + extreme) / 2.0
    if rest <= extreme:
        return 0.0
    start = frame
    while start > 0 and signal[start - 1] < level:
        start -= 1
    end = frame
    last = len(signal) - 1
    while end < last and signal[end + 1] < level:
        end += 1
    return (end - start) / fps


def _merge_peaks(peaks: list[tuple[int, float]],
                 window_frames: int) -> list[tuple[int, float]]:
    """Collapse peaks closer together than `window_frames`, keeping the strongest."""
    merged: list[tuple[int, float]] = []
    for frame, height in sorted(peaks):
        if merged and frame - merged[-1][0] <= window_frames:
            if height > merged[-1][1]:
                merged[-1] = (frame, height)
        else:
            merged.append((frame, height))
    return merged


def detect_events(track: Track, signals: Signals,
                  discipline: str = "unknown") -> list[Event]:
    fps = track.fps
    events: list[Event] = []

    # KICK. Two movements, two detectors, and the discipline says which.
    #
    # A flutter takes turns, so its strokes live in the DIFFERENCE between the
    # legs: seen from overhead a leg foreshortens whether it swings up or
    # down, so the two leg-length signals can look in phase even while the
    # legs alternate, but the difference still swings once per cycle.
    #
    # A breaststroke kick moves both legs as one, so that difference is noise.
    # Counting its extremes read 49 kicks on a window a person counted 3.
    # There the signal is both legs drawing in together.
    #
    # Without a discipline the signal decides, by whether the legs differ more
    # than they move together.
    if discipline == "bifins":
        per_leg = _alternating_kicks(track, signals)
    elif discipline in ("dnf", "monofin"):
        per_leg = _symmetric_kicks(track, signals)
    elif _alternates(signals, fps):
        per_leg = _alternating_kicks(track, signals)
    else:
        per_leg = _symmetric_kicks(track, signals)
    alternating = discipline == "bifins" or (
        discipline not in ("dnf", "monofin") and _alternates(signals, fps))

    if not per_leg:
        fallback: list[tuple[int, float]] = []
        widths: dict[int, float] = {}
        for velocity in signals.knee_velocity_legs.values():
            peaks, props = find_peaks(
                velocity,
                height=KICK_MIN_ANGULAR_VELOCITY,
                prominence=KICK_MIN_PROMINENCE,
                distance=max(1, int(round(KICK_MIN_INTERVAL_S * fps))),
            )
            fallback.extend(zip(peaks.tolist(), props["peak_heights"].tolist()))
            widths.update({int(p): KICK_MIN_INTERVAL_S for p in peaks})
        per_leg = [(p, h, widths.get(p, 0.0))
                   for p, h in _merge_peaks(fallback,
                                            int(round(KICK_MERGE_S * fps)))]

    for peak, height, duration in per_leg:
        # Prominences are deg/s on the per-knee route and torso lengths on the
        # difference route, so each is scaled against its own typical swing.
        strength = height / max(_kick_swing(signals, fps, alternating), 1e-9)
        events.append(Event(int(peak), track.time_of(int(peak)), "KICK",
                            _confidence(track, int(peak), "KICK", strength),
                            duration_s=duration))

    # PULL: minima of the wrist-to-hip axial distance (hands arriving at the hips).
    pull_peaks, pull_props = find_peaks(
        -signals.wrist_axial,
        prominence=PULL_MIN_PROMINENCE,
        distance=max(1, int(round(PULL_MIN_INTERVAL_S * fps))),
    )
    lookback = max(1, int(round(PULL_REACH_LOOKBACK_S * fps)))
    for peak, prominence in zip(pull_peaks, pull_props["prominences"]):
        lo = max(0, int(peak) - lookback)
        window = signals.wrist_axial[lo:int(peak) + 1]
        reach = float(np.nanmax(window))
        travel = reach - float(signals.wrist_axial[int(peak)])
        if travel < PULL_MIN_REACH_TRAVEL_TORSOS:
            continue  # hands were already at the hips; that is posture, not a pull
        strength = travel / (2.0 * PULL_MIN_REACH_TRAVEL_TORSOS)
        # The hands rest at full reach through a glide, so the time since the
        # reach was at its highest is not the pull: it is the glide plus the
        # pull. Measure the excursion instead, the stretch where the hands are
        # more than halfway in from that reach.
        duration = _excursion_seconds(signals.wrist_axial, int(peak), fps,
                                      float(np.percentile(
                                          signals.wrist_axial, 75)))
        events.append(Event(int(peak), track.time_of(int(peak)), "PULL",
                            _confidence(track, int(peak), "PULL", strength),
                            duration_s=duration))

    # TURN: the body axis swinging through roughly half a rotation, qualified
    # (see the config block): the heading must stay reversed, the torso must
    # still lie flat in view, and swimming must continue. Otherwise it is
    # wobble (dropped) or the diver surfacing (labelled SURFACE, no lap split).
    stroke_frames = np.array(sorted(e.frame for e in events), dtype=int)
    mid_sh = (track.xy[:, L_SHOULDER] + track.xy[:, R_SHOULDER]) / 2.0
    mid_hp = (track.xy[:, L_HIP] + track.xy[:, R_HIP]) / 2.0
    torso_len = np.linalg.norm(mid_sh - mid_hp, axis=1)
    torso_med = float(np.nanmedian(torso_len[track.detected])) if track.detected.any() else float("nan")
    n = track.n_frames

    # Pool-relative hip track, in torso lengths: the diver's own path with the
    # camera's travel taken back out.
    pool_pos = (mid_hp - np.cumsum(track.camera_step, axis=0)) / (
        torso_med if np.isfinite(torso_med) and torso_med > 1.0 else 1.0)
    min_lap_s = _min_lap_seconds(track, torso_med, pool_pos)

    turn_peaks, turn_props = find_peaks(
        np.abs(signals.axis_rotation),
        height=TURN_MIN_ROTATION_DEG,
        distance=max(1, int(round(min_lap_s * fps))),
    )
    for peak, height in zip(turn_peaks, turn_props["peak_heights"]):
        p = int(peak)
        near, far = int(round(TURN_PERSIST_NEAR_S * fps)), int(round(TURN_PERSIST_FAR_S * fps))
        b0, b1 = max(0, p - far), max(0, p - near)
        a0, a1 = min(n, p + near), min(n, p + far)
        if b1 > b0 and a1 > a0:
            net = abs(float(np.nanmean(signals.axis_angle[a0:a1]))
                      - float(np.nanmean(signals.axis_angle[b0:b1])))
            if net < TURN_PERSIST_MIN_DEG:
                continue  # the heading came back: wobble, not a turn
        # too close to a clip edge to confirm persistence: fall through, the
        # flat-torso and swims-on checks below decide what it was
        half = max(1, int(round(0.5 * fps)))
        flat = (np.isfinite(torso_med)
                and float(np.nanmedian(torso_len[max(0, p - half):min(n, p + half)]))
                >= TURN_MIN_TORSO_SHARE * torso_med)
        swims_on = bool(np.any((stroke_frames > p)
                               & (stroke_frames <= p + int(round(TURN_STROKE_AFTER_S * fps)))))

        reversal = _travel_reversal(pool_pos, p, fps)
        if (flat and swims_on and reversal is not None
                and reversal < TURN_MIN_TRAVEL_REVERSAL_DEG):
            # Still swimming the same way: the body rolled, the diver did not
            # turn. Not a lap boundary and not a surface either, so drop it.
            continue

        kind = "TURN" if (flat and swims_on) else "SURFACE"
        strength = height / 180.0
        events.append(Event(p, track.time_of(p), kind,
                            _confidence(track, p, "TURN", strength)))

    events.sort(key=lambda e: e.frame)
    return events


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

def _glide_intervals(strokes: list["Event"]) -> list[tuple[float, float]]:
    """The stretches between strokes where the diver is doing nothing.

    Measured from the END of one stroke to the START of the next, because a
    stroke is a movement with a length and not an instant. Counting centre to
    centre charges the glide with the strokes themselves: a no-fins dive with
    fifteen strokes over 28 seconds came out at 99% glide, which cannot be
    true, since the strokes have to happen somewhere in those 28 seconds.

    Returned as intervals rather than lengths, because a glide can straddle
    the boundary between two phases and only the part inside a phase belongs
    to it.
    """
    out: list[tuple[float, float]] = []
    for first, second in zip(strokes, strokes[1:]):
        start, end = first.end_s, second.start_s
        if end - start >= GLIDE_MIN_S:
            out.append((start, end))
    return out


def _overlap(interval: tuple[float, float], start: float, end: float) -> float:
    a, b = interval
    return max(0.0, min(b, end) - max(a, start))


@dataclass
class Phase:
    """One window of an attempt: start, middle or end."""
    label: str
    start_s: float
    end_s: float
    strokes: list[Event]
    glide_total_s: float   # already clipped to this window
    glide_count: int
    shows_glide: bool

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s

    def count(self, kind: str) -> int:
        return sum(1 for e in self.strokes if e.kind == kind)

    def per_minute(self, kind: str) -> float:
        """Pulls or kicks per minute. Never the two added together: 11 pulls
        and 71 kicks reading as one rate is a number no coach can use."""
        if self.duration_s <= 0:
            return 0.0
        return self.count(kind) * 60.0 / self.duration_s

    @property
    def glide_share(self) -> float:
        if self.duration_s <= 0:
            return 0.0
        return self.glide_total_s / self.duration_s


@dataclass
class Attempt:
    """One dive: first stroke to last stroke, with the gaps inside it."""
    index: int
    start_s: float
    end_s: float
    events: list[Event]
    discipline: str = "unknown"

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s

    @property
    def strokes(self) -> list[Event]:
        return [e for e in self.events if e.kind in ("PULL", "KICK")]

    def count(self, kind: str) -> int:
        return sum(1 for e in self.events if e.kind == kind)

    def per_minute(self, kind: str) -> float:
        if self.duration_s <= 0:
            return 0.0
        return self.count(kind) * 60.0 / self.duration_s

    @property
    def shows_glide(self) -> bool:
        """Whether a glide figure means anything in this discipline."""
        return self.discipline in GLIDE_DISCIPLINES

    @property
    def gaps(self) -> np.ndarray:
        """Seconds between consecutive strokes."""
        times = [e.time_s for e in self.strokes]
        return np.diff(times) if len(times) >= 2 else np.array([])

    def intervals(self, kind: str) -> np.ndarray:
        """Seconds between consecutive strokes of one kind. For a continuous
        discipline this is the rhythm, which is what a gap actually measures
        there."""
        times = [e.time_s for e in self.events if e.kind == kind]
        return np.diff(times) if len(times) >= 2 else np.array([])

    @property
    def glide_intervals(self) -> list[tuple[float, float]]:
        return _glide_intervals(self.strokes)

    @property
    def glides(self) -> np.ndarray:
        return np.array([b - a for a, b in self.glide_intervals])

    @property
    def glide_total_s(self) -> float:
        return float(self.glides.sum()) if len(self.glides) else 0.0

    @property
    def glide_share(self) -> float:
        return self.glide_total_s / self.duration_s if self.duration_s > 0 else 0.0

    def phases(self) -> list["Phase"]:
        """Split the attempt into start, middle and end using PHASE_SPLIT.

        Divers commonly wind up over the finish: strokes come closer together
        and the glides shorten. One number over the whole attempt averages
        exactly that away.

        A glide that straddles a boundary is split across the two phases by
        overlap. Counting the whole gap in the phase its closing stroke fell
        in is what produced a 109% glide share on the session of 18-10: the
        phase was credited with seconds that lay outside it.
        """
        edges = [self.start_s]
        for share in PHASE_SPLIT[:-1]:
            edges.append(edges[-1] + self.duration_s * share)
        edges.append(self.end_s)

        glides = self.glide_intervals
        out: list[Phase] = []
        for number, label in enumerate(("start", "middle", "end")):
            start, end = edges[number], edges[number + 1]
            last = number == len(PHASE_SPLIT) - 1
            strokes = [e for e in self.strokes
                       if start <= e.time_s < end or (last and e.time_s == end)]
            inside = [_overlap(g, start, end) for g in glides]
            out.append(Phase(label, start, end, strokes,
                             glide_total_s=float(sum(inside)),
                             glide_count=sum(1 for v in inside if v > 0),
                             shows_glide=self.shows_glide))
        return out

    def finish_ratio(self, kind: str) -> float | None:
        """End rate over start rate for one stroke kind. Above 1.15 reads as a
        wind-up, below 0.85 as a fade.

        None when the start phase holds too few of that kind for the
        denominator to mean anything, which is the common case for pulls in a
        fin discipline.
        """
        phases = self.phases()
        if phases[0].count(kind) < FINISH_RATIO_MIN_STROKES:
            return None
        first = phases[0].per_minute(kind)
        return phases[2].per_minute(kind) / first if first > 0 else None

    def peak_phase(self, kind: str) -> str:
        """Which phase carried the highest rate of this stroke kind."""
        phases = self.phases()
        return max(phases, key=lambda phase: phase.per_minute(kind)).label

    @property
    def main_stroke(self) -> str:
        """The stroke kind this discipline is actually about."""
        if self.discipline == "dnf":
            return "PULL" if self.count("PULL") >= self.count("KICK") else "KICK"
        return "KICK"


def verify_shares(attempts: list[Attempt]) -> None:
    """A share of a window can never exceed the window.

    If one does, a calculation is wrong, and a wrong number that reaches a
    report gets shared and screenshotted. So the run stops here rather than
    printing it.
    """
    for attempt in attempts:
        if attempt.glide_share > 1.0 + SHARE_EPSILON:
            sys.exit(f"Attempt {attempt.index}: glide share "
                     f"{attempt.glide_share * 100:.1f}% exceeds 100%. "
                     f"That is a bug, not a dive.")
        for phase in attempt.phases():
            if phase.glide_share > 1.0 + SHARE_EPSILON:
                sys.exit(f"Attempt {attempt.index}, {phase.label} phase: glide "
                         f"share {phase.glide_share * 100:.1f}% exceeds 100%. "
                         f"That is a bug, not a dive.")


def segment_attempts(events: list[Event],
                     discipline: str = "unknown") -> list[Attempt]:
    """Split the clip into attempts on long silences between strokes.

    Boundaries are the first and last stroke, not the push-off and the wall: we
    cannot see either reliably, so we report what we can actually measure and
    say so. That makes the duration a slight underestimate of the real dive.
    """
    strokes = [e for e in events if e.kind in ("PULL", "KICK")]
    if not strokes:
        return []

    groups: list[list[Event]] = [[strokes[0]]]
    for event in strokes[1:]:
        if event.time_s - groups[-1][-1].time_s > ATTEMPT_MAX_STROKE_GAP_S:
            groups.append([event])
        else:
            groups[-1].append(event)

    attempts: list[Attempt] = []
    for group in groups:
        if len(group) < ATTEMPT_MIN_STROKES:
            continue
        start, end = group[0].time_s, group[-1].time_s
        inside = [e for e in events if start <= e.time_s <= end]
        attempts.append(Attempt(len(attempts) + 1, start, end, inside,
                                discipline=discipline))
    return attempts


def build_summary(track: Track, events: list[Event],
                  attempts: list[Attempt], window_cut: bool = False) -> list[str]:
    """Human-readable summary block. Also written next to the CSV."""
    lines: list[str] = []
    duration = track.n_frames / track.fps

    lines.append(f"clip length         {duration:.1f}s")
    for kind in ("PULL", "KICK", "TURN", "SURFACE"):
        found = [e for e in events if e.kind == kind]
        if kind == "SURFACE" and not found:
            continue
        mean_conf = np.mean([e.confidence for e in found]) if found else 0.0
        lines.append(f"{kind.lower():<19} {len(found):>3}  "
                     f"(mean confidence {mean_conf:.2f})")

    lines.append("")
    if not attempts:
        lines.append(f"attempts: none. An attempt needs at least "
                     f"{ATTEMPT_MIN_STROKES} strokes with no gap longer than "
                     f"{ATTEMPT_MAX_STROKE_GAP_S:.0f}s.")
        return lines

    lines.append(f"attempts: {len(attempts)}")
    if track.start_frame or window_cut:
        lines.append("WINDOW: --from/--to is in use, so start, middle and end "
                     "are the phases of")
        lines.append("the window, not of the dive. Cut off a finish and the "
                     "finish ratio goes with it.")
    lines.append("(measured first stroke to last stroke, so the push-off glide "
                 "and the glide into the wall are not counted)")

    for attempt in attempts:
        glides = attempt.glides
        lines.append("")
        lines.append(f"  ATTEMPT {attempt.index}   "
                     f"{attempt.start_s:.1f}s to {attempt.end_s:.1f}s   "
                     f"duration {attempt.duration_s:.1f}s")
        lines.append(f"    discipline         {attempt.discipline}")
        lines.append(f"    pulls              {attempt.count('PULL'):>3}  "
                     f"({attempt.per_minute('PULL'):.1f} per minute)")
        lines.append(f"    kicks              {attempt.count('KICK'):>3}  "
                     f"({attempt.per_minute('KICK'):.1f} per minute)")
        lines.append(f"    turns              {attempt.count('TURN'):>3}")

        # The kick rhythm is a plain measurement, so it is shown whatever the
        # discipline. The glide figure is an interpretation and is not.
        kick_intervals = attempt.intervals("KICK")
        if len(kick_intervals):
            lines.append(f"    kick rhythm        "
                         f"{np.median(kick_intervals):.2f}s between kicks "
                         f"(median), spread "
                         f"{np.percentile(kick_intervals, 25):.2f}-"
                         f"{np.percentile(kick_intervals, 75):.2f}s")

        if attempt.shows_glide:
            if len(glides):
                lines.append(f"    glide total        {attempt.glide_total_s:5.1f}s  "
                             f"({attempt.glide_share * 100:.0f}% of the attempt, "
                             f"gaps over {GLIDE_MIN_S:.1f}s)")
                lines.append(f"    glides             {len(glides)} over "
                             f"{GLIDE_MIN_S:.1f}s, longest {glides.max():.2f}s, "
                             f"mean {glides.mean():.2f}s")
            else:
                lines.append(f"    glide total          0.0s  "
                             f"(no gap longer than {GLIDE_MIN_S:.1f}s)")
        elif attempt.discipline == "unknown":
            lines.append("    glide              not reported: without "
                         "--discipline the tool cannot tell")
            lines.append("                       a glide from a kick rhythm. "
                         "See the kick rhythm above.")
        else:
            lines.append(f"    glide              not reported for "
                         f"{attempt.discipline}: a gap between kicks is the "
                         f"rhythm,")
            lines.append(f"                       not a glide. See the kick "
                         f"rhythm above.")

        turns_in = [e for e in attempt.events if e.kind == "TURN"]
        if turns_in:
            bounds = [attempt.start_s] + [t.time_s for t in turns_in] + [attempt.end_s]
            lines.append(f"    laps (split on {len(turns_in)} turn(s)):")
            for lap in range(len(bounds) - 1):
                start, end = bounds[lap], bounds[lap + 1]
                in_lap = [e for e in attempt.strokes if start <= e.time_s < end]
                pulls = sum(1 for e in in_lap if e.kind == "PULL")
                kicks = sum(1 for e in in_lap if e.kind == "KICK")
                lines.append(f"      lap {lap + 1}: {end - start:5.1f}s  "
                             f"{_count_word(pulls, 'pull'):>9}  "
                             f"{_count_word(kicks, 'kick'):>9}")

        lines.append("")
        lines.append("    start / middle / end of the attempt:")
        if attempt.shows_glide:
            lines.append("      phase   window         P  P/min    K  K/min  "
                         "glide s  glide %")
        else:
            lines.append("      phase   window         P  P/min    K  K/min")
        for phase in attempt.phases():
            window = (f"{phase.start_s - attempt.start_s:4.1f}-"
                      f"{phase.end_s - attempt.start_s:4.1f}s")
            row = (f"      {phase.label:<7} {window:<13} "
                   f"{phase.count('PULL'):>2} {phase.per_minute('PULL'):6.1f}  "
                   f"{phase.count('KICK'):>3} {phase.per_minute('KICK'):6.1f}")
            if attempt.shows_glide:
                row += (f"  {phase.glide_total_s:7.1f}  "
                        f"{phase.glide_share * 100:6.0f}%")
            lines.append(row)

        # Only the stroke the discipline is about. A bifin diver's pulls are
        # the push-off and the turns, so a "pulls finish ratio" of 0.00 is
        # arithmetically true and says nothing a coach can use. Both ratios
        # stay in attempts.csv for anyone who wants them.
        for kind in (attempt.main_stroke,):
            ratio = attempt.finish_ratio(kind)
            label = kind.lower() + "s"
            if ratio is None:
                lines.append(f"      {label} finish ratio: too few in the start "
                             f"phase to divide by")
                continue
            if ratio >= 1.15:
                verdict = "finishes faster than it starts"
            elif ratio <= 0.85:
                verdict = "finishes slower than it starts"
            else:
                verdict = "starts and finishes at the same rate"
            lines.append(f"      {label} finish ratio {ratio:.2f}: {verdict}")
            peak = attempt.peak_phase(kind)
            if peak != "end":
                lines.append(f"        but the fastest phase for {label} was the "
                             f"{peak}, so this is not a finish burst")
    return lines


# ---------------------------------------------------------------------------
# Pass 2: overlay rendering
# ---------------------------------------------------------------------------

def _pose_connections() -> list[tuple[int, int]]:
    from mediapipe.tasks.python.vision import PoseLandmarksConnections
    return [(c.start, c.end) for c in PoseLandmarksConnections.POSE_LANDMARKS]


def _ui_scale(width: int, height: int) -> float:
    """Overlay sizes are written for a 1080-tall frame and scaled from there,
    so the panel stays readable on a 4K clip and does not swamp a phone clip."""
    return float(np.clip(max(width, height) / 1080.0, 0.55, 3.0))


def _visibility_colour(visibility: float) -> tuple[int, int, int]:
    """Red below the floor, through amber, to green at full confidence."""
    v = float(np.clip(visibility, 0.0, 1.0))
    if v < VISIBILITY_FLOOR:
        return (60, 60, 235)
    t = (v - VISIBILITY_FLOOR) / (1.0 - VISIBILITY_FLOOR)
    return (int(60 + 60 * t), int(140 + 100 * t), int(235 - 145 * t))


def _draw_skeleton(frame: np.ndarray, points: np.ndarray, visibility: np.ndarray,
                   connections: list[tuple[int, int]], scale: float) -> None:
    thickness = max(1, int(round(2 * scale)))
    radius = max(2, int(round(4 * scale)))
    for start, end in connections:
        if min(visibility[start], visibility[end]) < 0.2:
            continue
        p1 = tuple(np.round(points[start]).astype(int))
        p2 = tuple(np.round(points[end]).astype(int))
        colour = _visibility_colour(min(visibility[start], visibility[end]))
        cv2.line(frame, p1, p2, colour, thickness, cv2.LINE_AA)
    for point, vis in zip(points, visibility):
        if vis < 0.2:
            continue
        centre = tuple(np.round(point).astype(int))
        cv2.circle(frame, centre, radius, _visibility_colour(vis), -1, cv2.LINE_AA)


def _draw_debug_panel(frame: np.ndarray, track: Track, index: int,
                      detected: bool, scale: float,
                      attempts: list["Attempt"] | None = None) -> None:
    """The step-0 panel: what the model saw, not what the diver did. Behind
    --debug-overlay, because a student reading "mean vis 0.97" learns nothing
    and a coach checking new footage needs exactly this."""
    now = track.time_of(index)
    lines = [f"t {now:6.2f}s   frame {index}"]
    current = next((a for a in (attempts or []) if a.start_s <= now <= a.end_s), None)
    if current:
        lines.append(f"ATTEMPT {current.index}  +{now - current.start_s:5.2f}s")
        lines.append(f"  {current.count('PULL')}P {current.count('KICK')}K "
                     f"{current.count('TURN')}T of {current.duration_s:.1f}s")
    if detected:
        vis = track.visibility[index]
        lines.append(f"mean vis {vis.mean():.2f}")
        for part in ("shoulders", "wrists", "hips", "knees", "ankles"):
            lines.append(f"  {part:<10}{vis[BODY_PARTS[part]].mean():.2f}")
    else:
        lines.append("NO DETECTION")

    pad = int(round(10 * scale))
    line_h = int(round(20 * scale))
    box_w = int(round(210 * scale))
    box_h = pad * 2 + line_h * len(lines)
    origin = int(round(10 * scale))
    font_scale = 0.45 * scale
    overlay = frame.copy()
    cv2.rectangle(overlay, (origin, origin),
                  (origin + box_w, origin + box_h), (20, 20, 20), -1)
    cv2.addWeighted(overlay, 0.55, frame, 0.45, 0, frame)
    for row, text in enumerate(lines):
        colour = (235, 235, 235)
        if text == "NO DETECTION":
            colour = (60, 60, 235)
        elif text.startswith("ATTEMPT"):
            colour = (120, 235, 255)
        baseline = origin + pad + line_h * (row + 1) - int(round(6 * scale))
        cv2.putText(frame, text, (origin + pad, baseline),
                    cv2.FONT_HERSHEY_SIMPLEX, font_scale, colour,
                    max(1, int(round(scale))), cv2.LINE_AA)


def _count_word(number: int, word: str) -> str:
    """One pull is a pull, not "1 pulls". The panel is read by the person in
    the video, so it should read like a sentence."""
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


@dataclass
class _CoachState:
    """What the coach panel shows at one instant.

    Every figure here is read off the same Attempt objects that write
    attempts.csv and the HTML report. The overlay never computes its own
    version of a number that also appears elsewhere.
    """
    attempt: "Attempt | None"
    lap: int
    pulls: int
    kicks: int
    elapsed_s: float
    glide_s: float | None            # None where the discipline has no glide
    lap_card: tuple | None           # the lap just finished, after a turn
    summary_for: "Attempt | None"    # the attempt that just ended


def _coach_state(attempts: list["Attempt"], now: float) -> _CoachState:
    current = next((a for a in attempts if a.start_s <= now <= a.end_s), None)

    if current is None:
        # Just after the last stroke, hold the summary of the attempt that ended.
        ended = next((a for a in attempts
                      if 0 <= now - a.end_s <= COACH_SUMMARY_CARD_S), None)
        return _CoachState(None, 0, 0, 0, 0.0, None, None, ended)

    turns = [e for e in current.events if e.kind == "TURN" and e.time_s <= now]
    done = [e for e in current.strokes if e.time_s <= now]
    pulls = sum(1 for e in done if e.kind == "PULL")
    kicks = sum(1 for e in done if e.kind == "KICK")

    glide_s = None
    if current.shows_glide and done:
        since = now - done[-1].time_s
        if since >= GLIDE_MIN_S:
            glide_s = since

    lap_card = None
    if turns and 0 <= now - turns[-1].time_s <= COACH_LAP_CARD_S:
        turn = turns[-1]
        lap_start = (turns[-2].time_s if len(turns) >= 2 else current.start_s)
        in_lap = [e for e in current.strokes
                  if lap_start <= e.time_s < turn.time_s]
        lap_card = (len(turns),
                    turn.time_s - lap_start,
                    sum(1 for e in in_lap if e.kind == "PULL"),
                    sum(1 for e in in_lap if e.kind == "KICK"))

    return _CoachState(current, len(turns) + 1, pulls, kicks,
                       now - current.start_s, glide_s, lap_card, None)


def _draw_card(frame: np.ndarray, lines: list[tuple[str, str]], scale: float,
               origin: tuple[int, int], title: str | None = None) -> None:
    """A translucent card of value plus small-print label.

    Sized for a phone held in the hand: the value is the size of a headline,
    the label and its trust word sit under it in small print.
    """
    pad = int(round(14 * scale))
    value_h = int(round(30 * scale))
    label_h = int(round(15 * scale))
    title_h = int(round(26 * scale)) if title else 0
    box_w = int(round(300 * scale))
    box_h = pad * 2 + title_h + len(lines) * (value_h + label_h)

    x, y = origin
    x = max(0, min(x, frame.shape[1] - box_w))
    y = max(0, min(y, frame.shape[0] - box_h))

    overlay = frame.copy()
    cv2.rectangle(overlay, (x, y), (x + box_w, y + box_h), (22, 22, 22), -1)
    cv2.addWeighted(overlay, 0.68, frame, 0.32, 0, frame)

    cursor = y + pad
    if title:
        cursor += int(round(19 * scale))
        cv2.putText(frame, title, (x + pad, cursor),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.62 * scale, (120, 235, 255),
                    max(1, int(round(1.6 * scale))), cv2.LINE_AA)
        cursor += title_h - int(round(19 * scale))

    for value, label in lines:
        cursor += int(round(22 * scale))
        cv2.putText(frame, value, (x + pad, cursor),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.78 * scale, (240, 240, 240),
                    max(1, int(round(1.8 * scale))), cv2.LINE_AA)
        cursor += value_h - int(round(22 * scale)) + int(round(11 * scale))
        cv2.putText(frame, label, (x + pad, cursor),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.38 * scale, (170, 170, 170),
                    max(1, int(round(scale))), cv2.LINE_AA)
        cursor += label_h - int(round(11 * scale))


def _draw_coach_panel(frame: np.ndarray, track: Track, index: int,
                      scale: float, attempts: list["Attempt"]) -> None:
    """What the diver did, in the video itself.

    People watch a video long before they open a spreadsheet, so the figures a
    coach would read out loud belong here. Every one of them carries its trust
    label in small print, because a number burned into a video gets shared and
    cannot pick up a footnote later.
    """
    state = _coach_state(attempts, track.time_of(index))
    margin = int(round(14 * scale))

    if state.summary_for is not None:
        _draw_attempt_summary(frame, state.summary_for, scale)
        return

    if state.attempt is None:
        return

    trust = report.stroke_trust(state.attempt.discipline, "PULL")
    kick_trust = report.stroke_trust(state.attempt.discipline, "KICK")
    rows = [
        (f"{state.elapsed_s:5.1f}s", "time into the attempt  ."
                                     "  first stroke to now"),
        (f"lap {state.lap}", "laps  .  turn detection not tested"),
        (_count_word(state.pulls, "pull"), f"pulls so far  .  {trust}"),
        (_count_word(state.kicks, "kick"), f"kicks so far  .  {kick_trust}"),
    ]
    if state.glide_s is not None:
        rows.append((f"{state.glide_s:4.1f}s glide",
                     "since the last stroke  .  indication"))
    _draw_card(frame, rows, scale, (margin, margin))

    if state.lap_card is not None:
        number, seconds, pulls, kicks = state.lap_card
        _draw_card(frame,
                   [(f"{seconds:.1f}s", "time for that lap  .  indication"),
                    (f"{_count_word(pulls, 'pull')}   "
                     f"{_count_word(kicks, 'kick')}",
                     f"over the lap  .  pulls {trust}, kicks {kick_trust}")],
                   scale,
                   (frame.shape[1] - int(round(300 * scale)) - margin, margin),
                   title=f"Lap {number} done")


def _draw_attempt_summary(frame: np.ndarray, attempt: "Attempt",
                          scale: float) -> None:
    """The card that stays up for a few seconds after the last stroke."""
    trust = report.stroke_trust(attempt.discipline, "PULL")
    kick_trust = report.stroke_trust(attempt.discipline, "KICK")
    phases = attempt.phases()
    rows = [
        (f"{attempt.duration_s:.1f}s", "first stroke to last  .  indication"),
        (f"{_count_word(attempt.count('PULL'), 'pull')}   "
         f"{_count_word(attempt.count('KICK'), 'kick')}",
         f"over the attempt  .  pulls {trust}, kicks {kick_trust}"),
        (_count_word(attempt.count("TURN") + 1, "lap"),
         "turn detection not tested"),
    ]
    if attempt.shows_glide:
        glides = attempt.glides
        rows.append((f"{attempt.glide_share * 100:.0f}% glide",
                     "of the attempt  .  indication"))
        if len(glides):
            rows.append((f"{glides.max():.1f}s longest glide",
                         "single longest gap  .  indication"))
    else:
        intervals = attempt.intervals("KICK")
        if len(intervals):
            rows.append((f"{np.median(intervals):.2f}s between kicks",
                         "median kick rhythm  .  indication"))
    rows.append((
        f"{phases[0].per_minute('KICK'):.0f} / "
        f"{phases[1].per_minute('KICK'):.0f} / "
        f"{phases[2].per_minute('KICK'):.0f}",
        "kicks per minute, start / middle / end  .  indication"))

    width = int(round(300 * scale))
    _draw_card(frame, rows, scale,
               ((frame.shape[1] - width) // 2, int(round(40 * scale))),
               title=f"Attempt {attempt.index}")


def _draw_timeline(frame: np.ndarray, track: Track, index: int,
                   events: list[Event], scale: float,
                   attempts: list["Attempt"] | None = None) -> None:
    height, width = frame.shape[:2]
    bar_h = int(round(TIMELINE_HEIGHT_PX * scale))
    top = height - bar_h
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, top), (width, height), (18, 18, 18), -1)
    cv2.addWeighted(overlay, 0.75, frame, 0.25, 0, frame)

    margin = int(round(20 * scale))
    span = max(1, width - 2 * margin)
    base_y = top + bar_h - int(round(16 * scale))
    tick = max(3, int(round(6 * scale)))
    thickness = max(1, int(round(2 * scale)))
    cv2.line(frame, (margin, base_y), (width - margin, base_y), (90, 90, 90),
             max(1, int(round(scale))), cv2.LINE_AA)

    for attempt in attempts or []:
        first = attempt.start_s * track.fps - track.start_frame
        last = attempt.end_s * track.fps - track.start_frame
        x0 = margin + int(span * first / max(1, track.n_frames - 1))
        x1 = margin + int(span * last / max(1, track.n_frames - 1))
        cv2.rectangle(frame, (x0, base_y - int(round(26 * scale))),
                      (x1, base_y + int(round(2 * scale))), (70, 60, 40), -1)
        cv2.putText(frame, str(attempt.index),
                    (x0 + int(round(2 * scale)), base_y - int(round(29 * scale))),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.35 * scale, (120, 235, 255),
                    max(1, int(round(scale))), cv2.LINE_AA)

    rows = {"PULL": 0, "KICK": 1, "TURN": 2, "SURFACE": 2}
    for event in events:
        x = margin + int(span * event.frame / max(1, track.n_frames - 1))
        offset = tick + rows[event.kind] * int(round(8 * scale))
        cv2.line(frame, (x, base_y - offset), (x, base_y - offset + tick),
                 EVENT_COLOURS[event.kind], thickness, cv2.LINE_AA)

    playhead = margin + int(span * index / max(1, track.n_frames - 1))
    cv2.line(frame, (playhead, top + tick), (playhead, base_y + tick),
             (255, 255, 255), max(1, int(round(scale))), cv2.LINE_AA)

    for column, (kind, colour) in enumerate(EVENT_COLOURS.items()):
        x = margin + column * int(round(70 * scale))
        cv2.putText(frame, kind, (x, height - int(round(4 * scale))),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4 * scale, colour,
                    max(1, int(round(scale))), cv2.LINE_AA)


def _draw_event_flash(frame: np.ndarray, track: Track, index: int,
                      events: list[Event], scale: float) -> None:
    window = max(1, int(round(EVENT_FLASH_S * track.fps)))
    active = [e for e in events if 0 <= index - e.frame < window]
    x = frame.shape[1] - int(round(260 * scale))
    for row, event in enumerate(active):
        text = f"{event.kind}  {event.confidence:.2f}"
        y = int(round((60 + row * 44) * scale))
        cv2.putText(frame, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0 * scale,
                    (0, 0, 0), max(3, int(round(5 * scale))), cv2.LINE_AA)
        cv2.putText(frame, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0 * scale,
                    EVENT_COLOURS[event.kind], max(1, int(round(2 * scale))),
                    cv2.LINE_AA)


class _VideoEncoder:
    """Writes frames to mp4 through ffmpeg when it is installed, and falls back
    to OpenCV's own encoder when it is not. The fallback works; it is just a
    fatter file with a less portable codec."""

    def __init__(self, path: Path, fps: float, width: int, height: int):
        self.path = path
        self.ffmpeg = find_ffmpeg()
        if self.ffmpeg:
            self.process = subprocess.Popen(
                [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "rawvideo", "-pix_fmt", "bgr24",
                 "-s", f"{width}x{height}", "-r", f"{fps}", "-i", "-",
                 "-an", "-c:v", "libx264", "-preset", "medium",
                 "-crf", str(OUTPUT_CRF), "-pix_fmt", "yuv420p", str(path)],
                stdin=subprocess.PIPE)
            self.writer = None
        else:
            self.process = None
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            self.writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
            if not self.writer.isOpened():
                sys.exit("Neither ffmpeg nor OpenCV could open an mp4 encoder.")

    def write(self, frame: np.ndarray) -> None:
        if self.process:
            self.process.stdin.write(frame.tobytes())
        else:
            self.writer.write(frame)

    def close(self) -> None:
        if self.process:
            self.process.stdin.close()
            self.process.wait()
        else:
            self.writer.release()


def render_overlay(video_path: Path, out_path: Path, track: Track,
                   events: list[Event],
                   attempts: list["Attempt"] | None = None,
                   debug: bool = False) -> None:
    connections = _pose_connections()
    scale = _ui_scale(track.width, track.height)
    cap = cv2.VideoCapture(str(video_path))
    if track.start_frame:
        cap.set(cv2.CAP_PROP_POS_FRAMES, track.start_frame)
    encoder = _VideoEncoder(out_path, track.fps, track.width, track.height)

    print(f"Rendering overlay to {out_path} ...")
    index = 0
    while True:
        ok, frame = cap.read()
        if not ok or index >= track.n_frames:
            break
        if track.detected[index]:
            _draw_skeleton(frame, track.xy[index], track.visibility[index],
                           connections, scale)
        if debug or not attempts:
            # No attempt means nothing a coach could read, so fall back to the
            # step-0 panel rather than drawing an empty card.
            _draw_debug_panel(frame, track, index, bool(track.detected[index]),
                              scale, attempts)
        else:
            _draw_coach_panel(frame, track, index, scale, attempts)
        if events:
            _draw_timeline(frame, track, index, events, scale, attempts)
            if debug:
                _draw_event_flash(frame, track, index, events, scale)
        encoder.write(frame)
        index += 1
        if index % 100 == 0:
            print(f"  frame {index}/{track.n_frames} ...", end="\r", flush=True)
    cap.release()
    encoder.close()
    print(" " * 40, end="\r")
    print(f"  wrote {out_path}")


# ---------------------------------------------------------------------------
# Output files
# ---------------------------------------------------------------------------

def write_events_csv(path: Path, events: list[Event]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp_s", "event", "confidence"])
        for event in events:
            writer.writerow([f"{event.time_s:.3f}", event.kind,
                             f"{event.confidence:.3f}"])
    print(f"  wrote {path}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def data_quality_problems(track: Track, signals: "Signals",
                          attempts: list[Attempt]) -> list[str]:
    """What is wrong with this footage, in words a coach can act on.

    The step-0 gate asks whether the model sees a diver at all. This asks the
    next question: is the footage steady and long enough that the numbers mean
    something. Both are cheaper to answer here than after a coach has acted on
    a number that was never trustworthy.

    Returned rather than printed, so the terminal and the HTML report show the
    same verdict instead of each deciding for itself.
    """
    problems: list[str] = []

    swing = float(np.ptp(track.camera_angle)) if COMPENSATE_CAMERA_ROTATION else 0.0
    if swing > QUALITY_MAX_CAMERA_ROTATION:
        problems.append(
            f"the camera turned {swing:.0f} deg over the clip. It is compensated "
            f"for, but every turn and every pull is read off an axis that was "
            f"moving. Rest the phone on something.")

    flip_share = signals.axis_flips / max(1, track.n_frames)
    if flip_share > QUALITY_MAX_FLIP_SHARE:
        problems.append(
            f"the model swapped head for feet on {flip_share * 100:.1f}% of "
            f"frames. A streamlined diver from directly above looks much the "
            f"same either way round. A little angle, or the head clearly in "
            f"shot, helps it decide.")

    if not attempts:
        problems.append(
            "no attempt was found. Either nothing was swum, or the strokes were "
            "not detected. Watch the overlay before blaming the swimmer.")
    else:
        short = [a for a in attempts if a.duration_s < QUALITY_MIN_ATTEMPT_S]
        if short:
            numbers = ", ".join(str(a.index) for a in short)
            problems.append(
                f"attempt(s) {numbers} run under {QUALITY_MIN_ATTEMPT_S:.0f}s. "
                f"The start / middle / end split needs a longer swim than that "
                f"to say anything.")

    return problems


def print_data_quality(problems: list[str]) -> None:
    print()
    print("-" * 62)
    print("DATA QUALITY FOR ATTEMPT NUMBERS")
    print("-" * 62)
    if problems:
        for problem in problems:
            for row, line in enumerate(textwrap.wrap(problem, width=56)):
                print(("  - " if row == 0 else "    ") + line)
        print()
        print("  The numbers below are still printed. Read them as indicative.")
    else:
        print("  Steady camera, consistent tracking, long enough attempts.")
        print("  Nothing here argues against reading the numbers as they stand.")
    print("-" * 62)


def _ratio_cell(ratio: float | None) -> str:
    """Empty rather than zero: a missing ratio must not average as one."""
    return "" if ratio is None else f"{ratio:.3f}"


def write_attempts_csv(path: Path, attempts: list[Attempt]) -> None:
    """One row per attempt. This is the table a coach compares across sessions."""
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        header = ["attempt", "discipline", "start_s", "end_s", "duration_s",
                  "pulls", "kicks", "turns",
                  "pulls_per_min", "kicks_per_min",
                  "kick_interval_median_s",
                  "glide_total_s", "glide_share", "longest_glide_s",
                  "pull_finish_ratio", "kick_finish_ratio"]
        for label in ("start", "middle", "end"):
            header += [f"{label}_pulls", f"{label}_pulls_per_min",
                       f"{label}_kicks", f"{label}_kicks_per_min",
                       f"{label}_glide_s", f"{label}_glide_share"]
        writer.writerow(header)

        for attempt in attempts:
            glides = attempt.glides
            kick_intervals = attempt.intervals("KICK")
            # Glide columns stay empty where a glide figure means nothing, so
            # a spreadsheet cannot average a number the tool refused to show.
            glide_cells = ([f"{attempt.glide_total_s:.3f}",
                            f"{attempt.glide_share:.4f}",
                            f"{glides.max():.3f}" if len(glides) else "0.000"]
                           if attempt.shows_glide else ["", "", ""])
            row = [
                attempt.index, attempt.discipline,
                f"{attempt.start_s:.3f}", f"{attempt.end_s:.3f}",
                f"{attempt.duration_s:.3f}",
                attempt.count("PULL"), attempt.count("KICK"),
                attempt.count("TURN"),
                f"{attempt.per_minute('PULL'):.2f}",
                f"{attempt.per_minute('KICK'):.2f}",
                f"{np.median(kick_intervals):.3f}" if len(kick_intervals) else "",
                *glide_cells,
                _ratio_cell(attempt.finish_ratio("PULL")),
                _ratio_cell(attempt.finish_ratio("KICK")),
            ]
            for phase in attempt.phases():
                row += [phase.count("PULL"), f"{phase.per_minute('PULL'):.2f}",
                        phase.count("KICK"), f"{phase.per_minute('KICK'):.2f}"]
                row += ([f"{phase.glide_total_s:.3f}",
                         f"{phase.glide_share:.4f}"]
                        if attempt.shows_glide else ["", ""])
            writer.writerow(row)
    print(f"  wrote {path}")


HISTORY_COLUMNS = [
    "session_date", "session", "discipline", "attempt", "duration_s",
    "pulls", "kicks", "turns",
    "pulls_per_min", "kicks_per_min", "kick_interval_median_s",
    "glide_total_s", "glide_share", "longest_glide_s",
    "pull_finish_ratio", "kick_finish_ratio",
    "start_kicks_per_min", "middle_kicks_per_min", "end_kicks_per_min",
    "start_pulls_per_min", "middle_pulls_per_min", "end_pulls_per_min",
    "start_glide_share", "middle_glide_share", "end_glide_share",
    "detection_rate", "camera_rotation_deg",
]


def _safe_label(label: str) -> str:
    """Turn a coach's label into a filename without inventing a new identity."""
    kept = [c if (c.isalnum() or c in "-_") else "-" for c in label.strip().lower()]
    cleaned = "".join(kept).strip("-")
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned or "unnamed"


def _history_rows(track: Track, attempts: list[Attempt], session: str,
                  session_date: str, discipline: str = "unknown") -> list[dict]:
    rows = []
    swing = float(np.ptp(track.camera_angle)) if track.n_frames else 0.0
    for attempt in attempts:
        glides = attempt.glides
        kick_intervals = attempt.intervals("KICK")
        phases = {phase.label: phase for phase in attempt.phases()}
        rows.append({
            "session_date": session_date,
            "session": session,
            "discipline": discipline,
            "attempt": attempt.index,
            "duration_s": f"{attempt.duration_s:.3f}",
            "pulls": attempt.count("PULL"),
            "kicks": attempt.count("KICK"),
            "turns": attempt.count("TURN"),
            "pulls_per_min": f"{attempt.per_minute('PULL'):.2f}",
            "kicks_per_min": f"{attempt.per_minute('KICK'):.2f}",
            "kick_interval_median_s": (f"{np.median(kick_intervals):.3f}"
                                       if len(kick_intervals) else ""),
            "glide_total_s": (f"{attempt.glide_total_s:.3f}"
                              if attempt.shows_glide else ""),
            "glide_share": (f"{attempt.glide_share:.4f}"
                            if attempt.shows_glide else ""),
            "longest_glide_s": (f"{glides.max():.3f}"
                                if attempt.shows_glide and len(glides) else ""),
            "pull_finish_ratio": _ratio_cell(attempt.finish_ratio("PULL")),
            "kick_finish_ratio": _ratio_cell(attempt.finish_ratio("KICK")),
            **{f"{label}_kicks_per_min": f"{phases[label].per_minute('KICK'):.2f}"
               for label in ("start", "middle", "end")},
            **{f"{label}_pulls_per_min": f"{phases[label].per_minute('PULL'):.2f}"
               for label in ("start", "middle", "end")},
            **{f"{label}_glide_share": (f"{phases[label].glide_share:.4f}"
                                        if attempt.shows_glide else "")
               for label in ("start", "middle", "end")},
            # Carried along so a trend is never read off badly shot sessions
            # without that being visible in the same table.
            "detection_rate": f"{track.detection_rate:.4f}",
            "camera_rotation_deg": f"{swing:.1f}",
        })
    return rows


def append_to_history(label: str, track: Track, attempts: list[Attempt],
                      session: str, session_date: str,
                      discipline: str = "unknown") -> Path:
    """Add this session's attempts to one athlete's history.

    Re-running the same session replaces its rows rather than duplicating them,
    so re-analysing after a config change is safe.
    """
    ATHLETES_DIR.mkdir(parents=True, exist_ok=True)
    path = ATHLETES_DIR / f"{_safe_label(label)}.csv"

    existing: list[dict] = []
    if path.exists():
        with path.open(newline="") as handle:
            existing = [row for row in csv.DictReader(handle)
                        if row.get("session") != session]

    rows = existing + _history_rows(track, attempts, session, session_date,
                                    discipline)
    rows.sort(key=lambda row: (row["session_date"], row["session"],
                               int(row["attempt"])))

    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HISTORY_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    sessions = len({row["session"] for row in rows})
    try:
        shown = path.relative_to(Path.cwd())
    except ValueError:
        shown = path
    print(f"  wrote {shown} ({len(rows)} attempts across {sessions} session(s))")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pose analysis for pool freediving videos.")
    parser.add_argument("video", type=Path, help="input mp4 (lives in videos/)")
    parser.add_argument("--overlay-only", action="store_true",
                        help="step 0: skeleton and tracking report, no events")
    parser.add_argument("--out-dir", type=Path, default=Path("output"),
                        help="where results are written (default: output/)")
    parser.add_argument("--name", default=None,
                        help="output basename (default: the input filename stem)")
    parser.add_argument("--from", dest="from_s", type=float, default=None,
                        metavar="SECONDS",
                        help="only analyse from this point in the video")
    parser.add_argument("--to", dest="to_s", type=float, default=None,
                        metavar="SECONDS",
                        help="only analyse up to this point (use with --from "
                             "for the count test)")
    parser.add_argument("--athlete", default=None, metavar="LABEL",
                        help="append this session's attempts to "
                             "athletes/<label>.csv, to track one person over "
                             "time. Use a label you can map to a person "
                             "yourself, not their full name")
    parser.add_argument("--discipline", default="unknown",
                        choices=list(DISCIPLINES) + list(DISCIPLINE_ALIASES),
                        metavar="{dnf,bifins,monofin,unknown}",
                        help="dnf (no fins), bifins, monofin. It decides "
                             "whether a gap between strokes is reported as "
                             "glide or as kick rhythm, and baselines do not "
                             "carry across disciplines, so set it when you "
                             "know it")
    parser.add_argument("--date", default=None, metavar="YYYY-MM-DD",
                        help="session date for the athlete history "
                             "(default: the video file's own date)")
    parser.add_argument("--debug-overlay", action="store_true",
                        help="draw the step-0 panel (tracking confidence per "
                             "body part) instead of the coach panel. Use it "
                             "when checking a new camera setup")
    parser.add_argument("--no-video", action="store_true",
                        help="skip rendering the overlay: numbers only, "
                             "about twice as fast")
    args = parser.parse_args()

    args.discipline = DISCIPLINE_ALIASES.get(args.discipline, args.discipline)

    if not args.video.exists():
        sys.exit(f"No such video: {args.video}")
    if args.from_s is not None and args.to_s is not None \
            and args.to_s <= args.from_s:
        sys.exit(f"--to ({args.to_s}) must come after --from ({args.from_s})")
    if args.overlay_only and args.no_video:
        sys.exit("--overlay-only and --no-video together would produce nothing.")

    if not find_ffmpeg() and not args.no_video:
        print("WARNING: ffmpeg is not installed. Falling back to OpenCV's own mp4")
        print("         encoder (mp4v): larger files, less portable than h264.")
        print(f"         Install it with:  {ffmpeg_install_hint()}")
        print()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.name or args.video.stem

    track = extract_track(args.video, args.from_s, args.to_s)
    if track.n_frames == 0:
        sys.exit("The requested window holds no frames.")
    passed = print_tracking_report(track, args.video)

    events: list[Event] = []
    attempts: list[Attempt] = []
    if args.overlay_only:
        print("Overlay-only mode: skipping event detection.")
    elif not passed:
        print("Detection rate is below the step-0 gate, so event detection is")
        print("skipped. Re-run with --overlay-only to inspect the skeleton, or fix")
        print("the footage. Events on landmarks this thin would be noise.")
    else:
        signals = compute_signals(track)
        if signals.axis_flips:
            share = signals.axis_flips / max(1, track.n_frames)
            print(f"Body axis flipped head-for-feet on {signals.axis_flips} frames "
                  f"({share * 100:.1f}%), corrected.")
            if share > 0.05:
                print("  That is a lot. The model is unsure which end of the diver is")
                print("  which, so treat the turn count with particular suspicion.")
        if signals.heading_flipped:
            print("Body axis pointed feet-first against the swim direction; the whole")
            print(f"  axis was inverted (swim-direction prior, "
                  f"{signals.heading_agreement * 100:.0f}% of moving frames agree).")
        elif np.isfinite(signals.heading_agreement) and signals.heading_agreement < 0.8:
            print(f"Heads-up: only {signals.heading_agreement * 100:.0f}% of moving frames"
                  " agree with the head direction. The axis, and with it the pull")
            print("  count, is less certain than usual on this clip.")
        events = detect_events(track, signals, args.discipline)
        write_events_csv(args.out_dir / f"{stem}-events.csv", events)

        attempts = segment_attempts(events, args.discipline)
        verify_shares(attempts)
        problems = data_quality_problems(track, signals, attempts)
        if args.discipline == "unknown" and attempts:
            print("No --discipline given, so no glide figure is reported: a gap")
            print("  between strokes is a glide in DNF and the kick rhythm in a fin")
            print("  discipline, and the tool cannot tell them apart by itself.")
        print_data_quality(problems)
        write_attempts_csv(args.out_dir / f"{stem}-attempts.csv", attempts)
        if args.athlete:
            session_date = args.date or datetime.fromtimestamp(
                args.video.stat().st_mtime).strftime("%Y-%m-%d")
            if not args.date:
                print(f"  session date {session_date}, taken from the video "
                      f"file. Override with --date.")
            append_to_history(args.athlete, track, attempts, stem, session_date,
                              args.discipline)

        summary = build_summary(track, events, attempts,
                                window_cut=args.to_s is not None)
        print()
        print("-" * 62)
        print(f"SUMMARY  -  {args.video.name}")
        print("-" * 62)
        for line in summary:
            print("  " + line)
        print("-" * 62)
        print()
        summary_path = args.out_dir / f"{stem}-summary.txt"
        summary_path.write_text("\n".join(summary) + "\n")
        print(f"  wrote {summary_path}")

        report_path = report.write_report(
            args.out_dir / f"{stem}-report.html",
            session=stem, video_name=args.video.name, track=track,
            attempts=attempts, problems=problems,
            discipline=args.discipline, session_date=args.date)

    if args.no_video:
        print()
        print("Skipped the overlay (--no-video). The numbers above have not been")
        print("checked against the footage by anyone, including you.")
    else:
        render_overlay(args.video, args.out_dir / f"{stem}-overlay.mp4", track,
                       events, attempts, debug=args.debug_overlay)
        print()
        print("Done. Watch the overlay before believing any number in the CSV.")


if __name__ == "__main__":
    main()
