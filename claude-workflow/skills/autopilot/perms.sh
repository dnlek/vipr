#!/usr/bin/env bash
# perms.sh <id>: print the Bash rules a todo.md step needs that no allowlist covers (one per line).
# perms.sh --text: same classifier over backticked tokens on stdin; prints every rule, no allowlist filter.
# id: "#192 c" | "192c" | "#192c". Run in repo root. Allowlists: allow.base, .autopilot/allow.txt, .claude/settings{,.local}.json permissions.allow.
set -u
d=$(dirname "$(readlink -f "$0")")
# --text: classify the backticked tokens of stdin (no todo.md, no allowlist filter) and print every rule; the one command-like test
if [ "${1:-}" = --text ]; then text=1; block=$(cat)
else
id=$(printf '%s' "$*" | tr -d '# ')
n=${id%%[!0-9]*}; l=${id#"$n"}
[ -n "$n" ] && [ -n "$l" ] && [ -f todo.md ] || exit 0
# step block: step line + following lines indented deeper
block=$(awk -v n="$n" -v l="$l" '
  function ind(s) { match(s, /^ */); return RLENGTH }
  inb && ($0 ~ /^[0-9]+\. \[.\] \*\*#/ || $0 ~ /^[[:space:]]*$/ || ind($0) <= si) { exit }
  inb { print; next }
  $0 ~ "^[0-9]+\\. \\[.\\] \\*\\*#" n "([^0-9]|$)" { item=1; next }
  $0 ~ /^[0-9]+\. \[.\] \*\*#/ { item=0 }
  item && ($0 ~ "^ *" l "\\. \\[" || $0 ~ "^ *- \\[.\\] \\*\\*" l "\\.") { inb=1; si=ind($0); print }
' todo.md)
fi
[ -n "$block" ] || exit 0
runners=' node python3 uv npx bash tsx '
isfile() { [[ $1 == *.mjs || $1 == *.js || $1 == *.sh || $1 == *.py || $1 == *.ts ]]; }
isrun() { [[ $1 == *.mjs || $1 == *.js || $1 == *.sh || $1 == *.py ]]; }
ispath() { [[ $1 == */* ]] || isfile "$1"; }
toks=()  # "<force>|<token>"
while IFS= read -r line; do
  force=0; [[ $line == *Blocked:* && $line == *denied* ]] && force=1
  while IFS= read -r t; do
    t=${t#\`}; t=${t%\`}; [ -n "$t" ] && toks+=("$force|$t")
  done < <(grep -o '`[^`]*`' <<<"$line")
done <<<"$block"
# dir of the first "interp dir/script" token, for bare script names
sdir=""
for e in "${toks[@]}"; do t=${e#*|}; read -ra w <<<"$t"
  [[ ${runners} == *" ${w[0]} "* && ${w[1]:-} == */* ]] && { sdir=${w[1]%/*}/; break; }
done
rules=()
for e in "${toks[@]}"; do
  force=${e%%|*}; t=${e#*|}; read -ra w <<<"$t"; [ ${#w[@]} -gt 0 ] || continue
  c=${w[0]}
  [[ $c =~ ^[A-Za-z0-9_./-]+$ ]] || continue
  if [ ${#w[@]} -eq 1 ] && [[ $c == */* ]]; then continue; fi   # file path alone
  if [ ${#w[@]} -eq 1 ] && isrun "$c"; then                      # bare script: resolve to sibling dir
    [ -n "$sdir" ] || continue
    case $c in *.py) i=python3;; *.sh) i=bash;; *) i=node;; esac
    rules+=("$i $sdir$c"); continue
  fi
  [ "$force" = 1 ] || command -v "$c" >/dev/null 2>&1 || [[ ${runners} == *" $c "* ]] || isrun "$c" || continue
  if [ "$c" = uv ] && [ "${w[1]:-}" = run ]; then
    if [ -n "${w[2]:-}" ] && ispath "${w[2]}"; then rules+=("uv run ${w[2]}"); else rules+=("uv run"); fi
  elif [[ ${runners} == *" $c "* ]] && [ -n "${w[1]:-}" ] && ispath "${w[1]}"; then rules+=("$c ${w[1]}")
  else rules+=("$c"); fi
done
[ -n "${text:-}" ] && { for r in "${rules[@]}"; do printf 'Bash(%s *)\n' "$r"; done | awk '!s[$0]++'; exit 0; }
# allowlists -> prefixes
pats=()
rd() { while IFS= read -r p; do [ -n "$p" ] && pats+=("$p"); done; }
[ -f "$d/allow.base" ] && rd < "$d/allow.base"
[ -f .autopilot/allow.txt ] && rd < .autopilot/allow.txt
for f in .claude/settings.json .claude/settings.local.json; do
  [ -f "$f" ] && rd < <(jq -r '.permissions.allow[]? // empty' "$f" 2>/dev/null)
done
covered() { # $1 = command prefix (no trailing space)
  local p b
  for p in "${pats[@]}"; do
    [[ $p == Bash\(*\) ]] || continue
    b=${p#Bash(}; b=${b%)}; b=${b/:\*/ *}
    if [[ $b == *\* ]]; then [[ "$1 " == "${b%\*}"* ]] && return 0
    else [ "$1" = "$b" ] && return 0; fi
  done
  return 1
}
for r in "${rules[@]}"; do covered "$r" || printf 'Bash(%s *)\n' "$r"; done | awk '!s[$0]++'
