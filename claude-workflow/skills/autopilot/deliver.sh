#!/usr/bin/env bash
# deliver.sh <id>: prepare the commit packet for todo item #<id>. Never commits or pushes.
# Run from the project root. Writes .autopilot/gates/deliver-<id>.md (kind: commit) or prints `deliver blocked: <n> findings`.
# Env: DELIVER_ATTR = attribution lines appended to every message (from the session's system reminder).
sd=$(dirname "$(readlink -f "$0")")
id=${1#\#}; [ -n "$id" ] || { echo "usage: deliver.sh <id>" >&2; exit 2; }

# gate: code sensor must print []
out=$(bash "$sd/sensors/code.sh" 2>/dev/null)
n=$(jq 'length' <<<"$out" 2>/dev/null) || n=1
if [ "$out" != "[]" ] && [ "${n:-1}" != 0 ]; then echo "deliver blocked: ${n:-1} findings"; exit 1; fi

# steps of the item: "<letter>\t<space-separated Files:>" (shortcut: Files: parsed from backticked tokens, `:line` and `(new)` dropped; upgrade if steps list files differently)
steps=$(awk -v id="$id" '
  /^[0-9]+\. / { on = ($0 ~ "\\*\\*#" id "([^0-9]|$)"); next }
  on && /^ +[a-z]\. \[x\]/ {
    l = $0; sub(/^ +/, "", l); letter = substr(l, 1, 1)
    f = ""; i = index($0, "Files:")
    if (i) { s = substr($0, i + 6); sub(/ (Reuse|Not):.*/, "", s); sub(/ `shortcut.*/, "", s)
      while (match(s, /`[^`]+`/)) { t = substr(s, RSTART + 1, RLENGTH - 2); s = substr(s, RSTART + RLENGTH); sub(/:[0-9]+(-[0-9]+)?$/, "", t); if (t ~ /^[A-Za-z0-9_.\/-]+$/) f = f " " t } }
    print letter "\t" f
  }' todo.md 2>/dev/null)
[ -n "$steps" ] || { echo "deliver blocked: no finished steps for #$id"; exit 1; }

changed=$(git status --porcelain -uall | sed -E 's/^...//; s/.* -> //')
# a file shared by two steps goes in the later one
declare -A owner; order=()
while IFS=$'\t' read -r letter files; do
  order+=("$letter")
  for f in $files; do grep -qxF "$f" <<<"$changed" && owner[$f]=$letter; done
done <<<"$steps"

rules='Write a git commit message. Format: first line `<type>(<scope>): <summary> (#'"$id"' <letters>)`, then 1-3 lines starting with `- `. type: feat, fix, refactor, perf, test, chore, or docs. Scope: the area name used in recent commits. Output only the message, no code fence.'
scopes=$(git log --oneline -10 2>/dev/null)
mkdir -p .autopilot/gates
g=.autopilot/gates/deliver-$id.md
tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
printf -- '---\nkind: commit\nstep: #%s\nask: Commit #%s?\n' "$id" "$id" > "$tmp"
any=
for letter in "${order[@]}"; do
  fl=(); for f in "${!owner[@]}"; do [ "${owner[$f]}" = "$letter" ] && fl+=("$f"); done
  [ ${#fl[@]} -gt 0 ] || continue
  mapfile -t fl < <(printf '%s\n' "${fl[@]}" | sort)
  cl=$(grep -E "^- #$id $letter:" CHANGELOG.md 2>/dev/null)
  msg=$(claude -p "$rules
Letters: $letter
CHANGELOG entry: $cl
Files: ${fl[*]}
Recent commits:
$scopes" 2>/dev/null </dev/null)
  [ -n "$msg" ] || msg="chore: #$id $letter"
  [ -n "${DELIVER_ATTR:-}" ] && msg="$msg
$DELIVER_ATTR"
  { printf 'files:\n'; printf '  - %s\n' "${fl[@]}"; printf 'message: |\n'; sed 's/^/  /' <<<"$msg"; } >> "$tmp"
  any=1
done
[ -n "$any" ] || { echo "deliver blocked: no changed files for #$id"; exit 1; }
printf 'approve-token: approved %s\n---\n' "$(date +%F)" >> "$tmp"
mv "$tmp" "$g"; trap - EXIT
echo "deliver packet: $g"
