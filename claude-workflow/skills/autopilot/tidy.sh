#!/usr/bin/env bash
# Tidies todo.md. No LLM. Run from project root. Writes todo.md (temp+mv), appends todo.done.md and .autopilot/tidy.log.
# (1) all steps done/skipped but parent open -> [x]; (2) [x] items done >3 days ago and in CHANGELOG.md -> todo.done.md;
# (3) renumber "N." of items in ## Plan 1..n. Prints "<n> changes".
[ -f todo.md ] || { echo "0 changes"; exit 0; }
D=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TODAY=${TIDY_TODAY:-$(date +%F)}
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
CL=/dev/null; [ -f CHANGELOG.md ] && CL=CHANGELOG.md
awk -v TODAY="$TODAY" -v CL="$CL" -v MOVED="$W/moved" -v CNT="$W/cnt" -f "$D/todo.awk" -e '
function days(d,  p) { split(d, p, "-"); return mktime(p[1] " " p[2] " " p[3] " 12 00 00") }
function inlog(id,  c) { c = "grep -qE \"" id "([^0-9]|$)\" \"" CL "\""; return system(c) == 0 }
BEGIN { today = days(TODAY) }
{ L[++n] = $0 }
END {
  for (i = 1; i <= n; i++) if (item(L[i])) { s[++nb] = i; id[nb] = I_ID }
  for (b = 1; b <= nb; b++) {
    e = s[b]; while (e + 1 <= n && !item(L[e+1]) && L[e+1] !~ /^## /) e++
    en[b] = e; num = (L[s[b]] ~ /^[0-9]+[a-z]*\. \[.\] /)
    ns = 0; open = 0; newest = 0
    for (j = s[b]; j <= e; j++) {
      if (j > s[b] && step(L[j])) { ns++; if (!(S_ST == "x" || S_ST == "-" || (S_ST == "~" && L[j] ~ /skipped/))) open = 1 }
      t = L[j]
      while (match(t, /done [0-9]{4}-[0-9]{2}-[0-9]{2}/)) { d = days(substr(t, RSTART + 5, 10)); if (d > newest) newest = d; t = substr(t, RSTART + RLENGTH) }
    }
    if (num && ns > 0 && !open && match(L[s[b]], /^[0-9]+[a-z]*\. \[[ ~]\]/)) { sub(/\[[ ~]\]/, "[x]", L[s[b]]); ch++ }
    if (num && L[s[b]] ~ /^[0-9]+[a-z]*\. \[x\]/ && newest > 0 && today - newest > 3 * 86400 && inlog(id[b])) { mv[b] = 1; ch++ }
  }
  plan = 0; c = 0; b = 1
  for (i = 1; i <= n; i++) {
    if (L[i] ~ /^## /) plan = (L[i] ~ /^## Plan/)
    while (b <= nb && s[b] < i) b++
    if (b <= nb && s[b] == i && mv[b]) { for (j = i; j <= en[b]; j++) print L[j] > MOVED; i = en[b]; continue }
    if (plan && b <= nb && s[b] == i && L[i] ~ /^[0-9]+[a-z]*\. \[.\] /) {
      o = L[i]; sub(/^[0-9]+[a-z]*\./, ++c ".", L[i]); if (L[i] != o) ch++
    }
    print L[i]
  }
  print ch + 0 > CNT
}' todo.md > "$W/new" || { echo "0 changes"; exit 1; }
n=$(cat "$W/cnt")
if [ "$n" -gt 0 ]; then
  [ -s "$W/moved" ] && cat "$W/moved" >> todo.done.md
  mv "$W/new" todo.md.tmp.$$ && mv todo.md.tmp.$$ todo.md
  mkdir -p .autopilot; echo "$(date +%FT%T) tidy: $n changes" >> .autopilot/tidy.log
fi
echo "$n changes"
