#!/bin/bash
# One-off setup for freedive-pose. Double-click me once on a new machine.
# Creates the Python environment and installs the pinned dependencies.
# Assumes macOS with Python 3 available (every recent Mac has it).
cd "$(dirname "$0")"
echo "Setting up freedive-pose..."

if ! command -v python3 >/dev/null; then
  echo "Python 3 is missing. Install it from python.org first, then run me again."
  exit 1
fi

python3 -m venv .venv || { echo "Could not create the environment."; exit 1; }
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt || {
  echo "Dependency install failed. Read requirements.txt for the pin notes."; exit 1; }

if command -v ffmpeg >/dev/null; then
  echo "ffmpeg found: good video output."
else
  echo "NOTE: ffmpeg not found. The tool still works with bigger, less portable files."
  echo "For best results: install Homebrew (brew.sh) and run: brew install ffmpeg"
fi

# The drop folder is gitignored and therefore absent in a fresh clone.
mkdir -p videos output

echo
echo "Done. Put a training video in the videos folder and double-click analyse.command."
