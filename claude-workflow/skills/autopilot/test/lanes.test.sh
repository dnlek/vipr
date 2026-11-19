#!/usr/bin/env bash
# Golden test for lanes.sh. Regenerate: UPDATE=1 bash test/lanes.test.sh
d=$(cd "$(dirname "$0")" && pwd); fail=0
for w in 40 100; do
  out=$(COLUMNS=$w LANES_NOW=1000000 bash "$d/../lanes.sh" < "$d/golden.json")
  [ -n "${UPDATE:-}" ] && printf '%s\n' "$out" > "$d/golden/lanes.$w.txt"
  if ! diff <(printf '%s\n' "$out") "$d/golden/lanes.$w.txt" >/dev/null; then echo "FAIL golden $w"; fail=1; fi
  if printf '%s\n' "$out" | awk -v w="$w" 'length($0)>w{bad=1} END{exit !bad}'; then echo "FAIL width $w"; fail=1; fi
done
c=$(COLUMNS=100 LANES_NOW=1000000 FORCE_COLOR=1 bash "$d/../lanes.sh" < "$d/golden.json")
[[ $c == *$'\033[31m'* ]] || { echo "FAIL colour"; fail=1; }
n=$(COLUMNS=100 LANES_NOW=1000000 bash "$d/../lanes.sh" < "$d/golden.json")
[[ $n != *$'\033'* ]] || { echo "FAIL no-colour"; fail=1; }
[ $fail = 0 ] && echo PASS; exit $fail
