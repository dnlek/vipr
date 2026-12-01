#!/usr/bin/env bash
# gitscan.sh: uncommitted-work watchdog. No LLM, never commits. Run from repo root.
# Prints one line when files > MAX_DIRTY(15), oldest dirty mtime > MAX_DIRTY_AGE_H(24)h, or unpushed > MAX_UNPUSHED(10). Else nothing.
# Untracked non-ignored files (outside .autopilot/) are counted in the line, not a trigger by themselves.
D=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
git rev-parse --git-dir >/dev/null 2>&1 || exit 0
P=$(mktemp); trap 'rm -f "$P"' EXIT
now=$(date +%s); n=0; unt=0; old=$now; skip=0
while IFS= read -r -d '' r; do
  if [ "$skip" = 1 ]; then skip=0; continue; fi
  x=${r:0:2}; p=${r:3}
  case $x in R*|C*) skip=1 ;; esac
  if [ "$x" = '??' ]; then
    case $p in .autopilot/*) continue ;; esac
    unt=$((unt + 1))
  fi
  n=$((n + 1)); printf '%s\n' "$p" >> "$P"
  m=$(stat -c %Y -- "$p" 2>/dev/null) && [ "$m" -lt "$old" ] && old=$m
done < <(git status --porcelain=v1 -z -uall)
age=$(((now - old) / 3600))
ahead=0
git rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1 && ahead=$(git rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)
{ [ "$n" -gt "${MAX_DIRTY:-15}" ] || { [ "$n" -gt 0 ] && [ "$age" -gt "${MAX_DIRTY_AGE_H:-24}" ]; } || [ "$ahead" -gt "${MAX_UNPUSHED:-10}" ]; } || exit 0
ids=""
if [ -f todo.md ] && [ -s "$P" ]; then
  ids=$(awk -v PF="$P" -f "$D/todo.awk" -e '
    BEGIN { while ((getline l < PF) > 0) dirty[l] = 1 }
    item($0) { cur = I_ID; inx = 0; next }
    step($0) { inx = (S_ST == "x") }
    $0 !~ /^[ \t]/ && !S_LET { inx = 0 }
    inx && match($0, /Files:.*/) {
      t = substr($0, RSTART)
      while (match(t, /`[^`]+`/)) {
        if (substr(t, RSTART + 1, RLENGTH - 2) in dirty && !(cur in seen)) { seen[cur] = 1; out = out (out == "" ? "" : " ") cur }
        t = substr(t, RSTART + RLENGTH)
      }
    }
    END { print out }' todo.md)
fi
o="oldest ${age}h"; [ -n "$ids" ] && o="$o, $ids"
s="dirty: $n files ($o)"
[ "$unt" -gt 0 ] && s="$s, $unt untracked"
[ "$ahead" -gt 0 ] && s="$s, $ahead unpushed"
echo "$s → /deliver"
