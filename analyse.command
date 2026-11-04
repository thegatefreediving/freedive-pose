#!/bin/bash
# The drop-folder runner. Double-click me and every new video in videos/ gets analysed.
# Already-analysed videos (a summary exists in output/) are skipped, so running me
# again only does the new ones. Results open in Finder when done.
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "No environment yet. Double-click install.command first."
  read -r -p "Press enter to close."; exit 1
fi

shopt -s nullglob
new_count=0
reports=()
for video in videos/*.mp4 videos/*.MP4 videos/*.mov videos/*.MOV; do
  name=$(basename "${video%.*}")
  # any earlier output counts as done, also overlay-only runs that stayed
  # below the step-0 gate and therefore never wrote a summary
  if compgen -G "output/${name}-*" >/dev/null; then
    continue
  fi
  echo "=== Analysing: $name ==="
  .venv/bin/python analyse.py "$video" || echo "!! $name failed; see the message above."
  reports+=("output/${name}-report.html")
  new_count=$((new_count + 1))
done

if [ "$new_count" -eq 0 ]; then
  echo "Nothing new to analyse. Put a video in videos/ and run me again."
else
  echo
  echo "Done: $new_count video(s) analysed."
  # The report is what a coach actually reads, so open that rather than a
  # folder full of CSVs (decided 18-9). The folder follows for the rest.
  for report in "${reports[@]}"; do
    [ -f "$report" ] && open "$report" 2>/dev/null || true
  done
  open output/ 2>/dev/null || true
fi
read -r -p "Press enter to close."
