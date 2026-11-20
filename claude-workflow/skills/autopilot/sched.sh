#!/usr/bin/env bash
# Picker: prints queued step ids to launch now, one per line (no LLM).
# Input: state JSON on stdin (else runs state.sh in cwd); Files: read from ./todo.md.
# Rules: <= slots-running; none if five/week pct >= cap; skip Files overlapping a
# running/already-picked step; a step with no Files runs only when nothing runs/picked.
# shortcut: Files overlap by path-prefix match; upgrade if globs are needed.
# shortcut: a running step's Files known only if its id/desc contains "#N x"; else it only occupies a slot.
D="$(cd "$(dirname "$0")" && pwd)"
if [ -t 0 ]; then s=$(bash "$D/state.sh"); else s=$(cat); fi
read -r free hot < <(jq -r '(.slots-(.running|length)) as $f | .usage as $u |
  ((($u.five.pct//0)>=($u.five.cap//80)) or (($u.week.pct//0)>=($u.week.cap//85))) as $h | "\($f) \($h)"' <<<"$s")
{ [ "$hot" = true ] || [ "${free:-0}" -le 0 ]; } && exit 0
declare -A F
while IFS=$'\t' read -r id files; do F[$id]=$files; done < <(awk '
  function out(  f,p,o) { if (k!="") { o=""; if (match(b,/Files:[^\n]*/)) { f=substr(b,RSTART+6,RLENGTH-6); sub(/(Reuse|shortcut|Test):.*/,"",f)
      while (match(f,/`[^`]+`/)) { p=substr(f,RSTART+1,RLENGTH-2); sub(/\/$/,"",p); o=o " " p; f=substr(f,RSTART+RLENGTH) } }
      print k "\t" o } k=""; b="" }
  /^(## |[0-9]+\. )/ && /#[0-9]+/ { out(); match($0,/#[0-9]+/); id=substr($0,RSTART,RLENGTH); next }
  match($0,/^[ \t]*[a-z]\. \[.\] /) { l=substr($0,RSTART,RLENGTH); out(); sub(/^[ \t]*/,"",l); k=id " " substr(l,1,1); b=$0; next }
  k!="" { b=b "\n" $0 }
  END { out() }' todo.md 2>/dev/null)
ov() { local a b; for a in $1; do for b in $2; do
  [[ $a == "$b" || $a == "$b"/* || $b == "$a"/* ]] && return 0; done; done; return 1; }
used=""; nrun=$(jq '.running|length' <<<"$s"); n=0
while IFS= read -r id; do [ -n "$id" ] && used+=" ${F[$id]:-}"; done < <(jq -r '.running[]|(.id+" "+.desc)|match("#[0-9]+ [a-z]").string' <<<"$s")
mapfile -t Q < <(jq -r '.queue[].id' <<<"$s")
for id in "${Q[@]}"; do
  [ "$n" -ge "$free" ] && break
  p=${id#\#}; [ -e ".autopilot/gates/${p// /-}.md" ] && continue  # open gate packet (e.g. kind: permission) -> not retried until cleared
  f=${F[$id]:-}
  if [ -z "${f// }" ]; then [ "$nrun" -eq 0 ] && [ "$n" -eq 0 ] && { echo "$id"; n=1; break; }; continue; fi
  ov "$f" "$used" && continue
  echo "$id"; used+=" $f"; n=$((n+1))
done
