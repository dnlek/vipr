#!/usr/bin/env bash
# Picker: prints queued step ids to launch now, one per line (no LLM).
# Input: state JSON on stdin (else runs state.sh in cwd); Files: read from ./todo.md.
# Rules: <= slots-running; none if five/week pct >= cap; skip Files overlapping a
# running/already-picked step; a step with no Files runs only when nothing runs/picked.
# shortcut: Files overlap by path-prefix match; upgrade if globs are needed.
# shortcut: a running step's Files known only if its id/desc contains "#N x"; else it only occupies a slot.
D="$(cd "$(dirname "$0")" && pwd)"
if [ -p /dev/stdin ] || [ -f /dev/stdin ]; then s=$(cat); else s=$(bash "$D/state.sh"); fi
read -r free hot < <(jq -r '(.slots-(.running|length)) as $f | .usage as $u |
  ((($u.five.pct//0)>=($u.five.cap//80)) or (($u.week.pct//0)>=($u.week.cap//85))) as $h | "\($f) \($h)"' <<<"$s")
{ [ "$hot" = true ] || [ "${free:-0}" -le 0 ]; } && exit 0
declare -A F
# Files: from the step block ("Files:" line), else every backticked repo path in the block that exists.
while IFS=$'\t' read -r id files; do F[$id]=$files; done < <(awk -f "$D/todo.awk" -e '
  function ok(p,  d) { if (p !~ /^[A-Za-z0-9_.@+\/-]+$/ || p ~ /^\//) return 0
    if (p !~ /\// && p !~ /\.[a-z]{1,5}$/) return 0
    if (system("test -e \"" p "\"") == 0) return 1
    if (p ~ /\//) { d=p; sub(/\/[^\/]*$/,"",d); return system("test -d \"" d "\"") == 0 }
    return 0 }
  function out(  f,p,o,r) { if (k!="") { o=""; if (match(b,/Files:[^\n]*/)) { f=substr(b,RSTART+6,RLENGTH-6); sub(/(Reuse|shortcut|Test):.*/,"",f)
      while (match(f,/`[^`]+`/)) { p=substr(f,RSTART+1,RLENGTH-2); sub(/\/$/,"",p); o=o " " p; f=substr(f,RSTART+RLENGTH) } }
      else { r=b; while (match(r,/`[^`]+`/)) { p=substr(r,RSTART+1,RLENGTH-2); r=substr(r,RSTART+RLENGTH)
        sub(/:[0-9]+(-[0-9]+)?$/,"",p); sub(/^\.\//,"",p); sub(/\/$/,"",p); if (ok(p) && index(o " "," " p " ")==0) o=o " " p } }
      print k "\t" o } k=""; b="" }
  item($0) { out(); id=I_ID; next }
  step($0) { out(); k=id " " S_LET; b=$0; next }
  k!="" && /^[^ \t]/ { out(); next }
  k!="" { b=b "\n" $0 }
  END { out() }' todo.md 2>/dev/null)
ov() { local a b; for a in $1; do for b in $2; do
  [[ $a == "$b" || $a == "$b"/* || $b == "$a"/* ]] && return 0; done; done; return 1; }
used=""; nrun=$(jq '.running|length' <<<"$s"); n=0
while IFS= read -r id; do [ -n "$id" ] && used+=" ${F[$id]:-}"; done < <(jq -r '.running[]|(.id+" "+.desc)|match("#[0-9]+ [a-z][0-9]*").string' <<<"$s")
mapfile -t Q < <(jq -r '.queue[].id' <<<"$s")
for id in "${Q[@]}"; do
  [ "$n" -ge "$free" ] && break
  p=${id#\#}; [ -e ".autopilot/gates/${p// /-}.md" ] && continue  # open gate packet (e.g. kind: permission) -> not retried until cleared
  f=${F[$id]:-}
  if [ -z "${f// }" ]; then [ "$nrun" -eq 0 ] && [ "$n" -eq 0 ] && { echo "$id"; n=1; break; }; continue; fi
  ov "$f" "$used" && continue
  echo "$id"; used+=" $f"; n=$((n+1))
done
