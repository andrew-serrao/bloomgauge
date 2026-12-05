#!/bin/sh
# CI's Python tests: every native/test_*.py file in its own process, 3 at a time, so the
# suite fits a hosted macOS runner. The long replay/simulation files below are left to
# `pnpm test` on a Mac (run them here with CI_PYTHON_ALL=1); on a runner they alone take
# longer than the job's time limit.
set -u
cd "$(dirname "$0")/../native" || exit 1
long='test_bug_matrix.py test_cache_fit.py test_guardian_controller.py test_guardian_fit24.py
test_guardian_replay.py test_guardian_shadow_replay.py test_guardian_sim.py test_keeps_earning_replay.py'
out=$(mktemp -d)
for f in test_*.py; do
  case " $(echo $long) " in *" $f "*) [ "${CI_PYTHON_ALL:-}" = 1 ] || { echo "skipped (long): $f"; continue; } ;; esac
  echo "$f"
done | grep -v '^skipped' > "$out/files"
grep -c . "$out/files" | sed 's/$/ test files/'
# -n 1 with the file as $2 (not -I{}): macOS xargs refuses a long -I command line.
xargs -n 1 -P 3 sh -c 'f=$2; s=$(date +%s); if /usr/bin/python3 -m unittest discover -q -s . -p "$f" >"$1/$f.log" 2>&1; then r=ok; else r=FAILED; fi; echo "$r $(( $(date +%s) - s ))s $f"' _ "$out" < "$out/files" | tee "$out/summary"
ran=$(grep -c . "$out/summary"); want=$(grep -c . "$out/files")
[ "$ran" -eq "$want" ] || { echo "Only $ran of $want test files ran"; exit 1; }
# A file that fails is run once more on its own: some tests time real threads and can lose a
# race on a busy 3-core runner. Passing alone is reported as flaky, not hidden.
failed=0; hard=""
for f in $(grep '^FAILED' "$out/summary" | awk '{print $3}'); do
  echo "::group::$f (first run)"; tail -60 "$out/$f.log"; echo "::endgroup::"
  if /usr/bin/python3 -m unittest discover -q -s . -p "$f" >"$out/$f.retry.log" 2>&1; then
    echo "::warning::$f failed under parallel load but passed when run alone (flaky)"
  else
    failed=$((failed + 1)); hard="$hard $f"; echo "::group::$f (run alone)"; tail -60 "$out/$f.retry.log"; echo "::endgroup::"
  fi
done
echo "Slowest:"; sort -t' ' -k2 -rn "$out/summary" | head -8
echo "$failed file(s) failed even when run alone:${hard:- none}"
[ "$failed" -eq 0 ]
