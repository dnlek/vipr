#!/usr/bin/env bash
# permgate.sh: write a permission packet (.autopilot/gates/<N>-<l>.md) for each queued step, and each [~] step
# with a "Blocked: ... denied" line, whose perms.sh output is non-empty. Run in repo root. Prints "gated <id>" per new packet.
set -u
d=$(dirname "$(readlink -f "$0")")
[ -f todo.md ] || exit 0
ids=$(bash "$d/state.sh" 2>/dev/null | jq -r '(.queue[]? | "\(.id)\tq"), (.blocked[]? | select(.why == "failed review") | "\(.id)\tb")') || exit 0
block() { # $1=N $2=letter: step line + deeper-indented lines (same walk as perms.sh)
  awk -v n="$1" -v l="$2" '
    function ind(s) { match(s, /^ */); return RLENGTH }
    inb && ($0 ~ /^[0-9]+\. \[.\] \*\*#/ || $0 ~ /^[[:space:]]*$/ || ind($0) <= si) { exit }
    inb { print; next }
    $0 ~ "^[0-9]+\\. \\[.\\] \\*\\*#" n "([^0-9]|$)" { item=1; next }
    $0 ~ /^[0-9]+\. \[.\] \*\*#/ { item=0 }
    item && ($0 ~ "^ *" l "\\. \\[" || $0 ~ "^ *- \\[.\\] \\*\\*" l "\\.") { inb=1; si=ind($0); print }
  ' todo.md
}
while IFS=$'\t' read -r id kind; do
  [ -n "$id" ] || continue
  k=${id//[# ]/}; n=${k%%[!0-9]*}; l=${k#"$n"}
  [ -n "$n" ] && [ -n "$l" ] || continue
  g=.autopilot/gates/$n-$l.md
  [ -e "$g" ] && continue
  b=$(block "$n" "$l")
  blk=$(grep -m1 'Blocked:.*denied' <<<"$b")
  [ "$kind" = b ] && [ -z "$blk" ] && continue
  rules=$(bash "$d/perms.sh" "$id")
  [ -n "$rules" ] || continue
  ev=$blk; [ -n "$ev" ] || ev=$(grep -m1 'Test:' <<<"$b"); [ -n "$ev" ] || ev=$(head -1 <<<"$b")
  ev=$(sed 's/^[[:space:]]*//' <<<"$ev")
  name=$(bash "$d/state.sh" | jq -r --arg i "$id" '[(.queue[]?, .blocked[]?) | select(.id == $i) | .name][0] // ""')
  mkdir -p .autopilot/gates
  {
    printf -- '---\nkind: permission\nstep: %s\nask: Step %s %s needs: %s. Allow for autopilot?\nrules:\n' \
      "$id" "$id" "$name" "$(paste -sd, <<<"$rules" | sed 's/,/, /g')"
    sed 's/^/  - /' <<<"$rules"
    printf 'evidence: %s\nrecommend: allow\n' "$ev"
    [ "$kind" = b ] && printf 'retry: yes\n'
    printf -- '---\n'
  } > "$g"
  echo "gated $id"
done <<<"$ids"
exit 0
