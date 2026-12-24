#!/bin/bash
# compare_output_process.sh ROUNDS UNIVERSES... : the real window without a
# screen, before and after in turns (docs/trials/d.md). JSON goes to $OUT.
# WINDOW=free lets the window grow with the project (see benchmark_window.py).
rounds=$1; shift; mkdir -p "$OUT"
for round in $(seq "$rounds"); do for universes in "$@"; do
  for process in $([ $((round % 2)) = 1 ] && echo 0 1 || echo 1 0); do
    LM_OUTPUT_PROCESS=$process python scripts/benchmark_window.py --offscreen \
      --universes "$universes" --seconds 6 --window "${WINDOW:-1600x1000}" \
      --json "$OUT/$universes-all-$process-$round.json" --only \
      "play, setup tab" "play, moving a block" "play, timeline without 3D" \
      "play and look, live tab" "play, timeline without 3D, output off"
  done; done; done
