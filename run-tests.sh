#!/usr/bin/env bash
# All tests, every file at the same time. Prints only what failed and a summary per file.
cd "$(dirname "$0")" || exit 1
out=$(mktemp -d)
trap 'rm -r "$out"' EXIT
pids=() names=() bad=0
for f in tests/test_*.py; do
  n=$(basename "$f" .py)
  python3 -m unittest -q "tests.$n" >"$out/$n" 2>&1 &
  pids+=($!) names+=("$n")
done
for i in "${!pids[@]}"; do
  if wait "${pids[$i]}"; then ok=ok; else ok=FAILED bad=1; fi
  echo "$ok ${names[$i]}: $(grep -E '^Ran ' "$out/${names[$i]}")"
  [ "$ok" = ok ] || tail -n "${LINES_SHOWN:-40}" "$out/${names[$i]}"
done
exit $bad
