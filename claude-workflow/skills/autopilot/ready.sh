#!/usr/bin/env bash
# Readiness detector (no LLM). Run from project root. Prints one line per state change;
# announced "<id> test|ship" pairs are remembered in .autopilot/ready.seen.
mkdir -p .autopilot
q=.autopilot/deliver.queue; dn=.autopilot/deliver.done
if [ "${1:-}" = drain ]; then  # run deliver.sh once per queued id, in the background; ids move to deliver.done
  touch "$q" "$dn"; sd=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
  while read -r id; do
    [ -n "$id" ] && ! grep -qxF "$id" "$dn" && { echo "$id" >> "$dn"; bash "$sd/deliver.sh" "$id" >/dev/null 2>&1 & }
  done < "$q"
  : > "$q"; exit 0
fi
seen=.autopilot/ready.seen; touch "$seen"
# per top-level item (fields split on \037, not tab: read collapses empty whitespace fields): N, done<TAB>title<TAB>tests joined<TAB>step letters (space-separated)
items=$(awk -f "$(dirname "${BASH_SOURCE[0]}")/todo.awk" -e '
  function flush() { if (n != "") printf "%s\037%d\037%s\037%s\037%s\n", n, (top || (steps != "" && !open)), title, tests, steps }
  item($0) { flush(); n = substr(I_ID, 2); open = 0; steps = ""; tests = ""
    if ($0 ~ /^#/) { top = 0; title = $0; sub(/^#+ .*#[0-9]+ *[—-]* */, "", title) }
    else { top = ($2 == "[x]"); title = $0; sub(/^[^*]*\*\*/, "", title); sub(/\*\*.*/, "", title); sub(/^#[0-9]+ *[—-]+ */, "", title) }
    next }
  /^#/ { flush(); n = ""; next }   # new section ends the item: trailing Test: lines must not leak
  n != "" && step($0) { steps = steps (steps == "" ? "" : " ") S_LET; if (S_ST != "x") open = 1; next }
  n != "" && /^ +Test:/ { t = $0; sub(/^ +Test: */, "", t); tests = tests (tests == "" ? "" : " ") t }
  END { flush() }' todo.md 2>/dev/null)
dirty=$(git status --porcelain -- . ':!.autopilot' 2>/dev/null)
ahead=$(git rev-list --count main..HEAD 2>/dev/null || echo 0)
while IFS=$'\037' read -r n done title tests steps; do
  [ "${done:-0}" = 1 ] || continue
  id="#$n"
  grep -qx "$id" .autopilot/ready.later 2>/dev/null && continue
  if ! grep -qx "$id test" "$seen"; then
    echo "$id test" >> "$seen"; echo "ready to test $id $title: ${tests:0:200}"
    grep -qxF "$id" "$q" .autopilot/deliver.done 2>/dev/null || echo "$id" >> "$q"; continue
  fi
  grep -qx "$id ship" "$seen" && continue
  [ -z "$dirty" ] && [ "$ahead" -gt 0 ] || continue
  bad=0
  for s in $steps; do
    r=$(jq -rs --arg id "$id$s" '[.[] | select(.id == $id)] | last | .result // ""' .autopilot/outcomes.jsonl 2>/dev/null)
    case "$r" in review|rejected) bad=1;; esac
  done
  [ $bad = 0 ] || continue
  echo "$id ship" >> "$seen"; echo "ready to ship $id $title: ask commit / push / merge / deploy preview"
done <<< "$items"
