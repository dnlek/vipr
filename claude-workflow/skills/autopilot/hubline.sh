#!/usr/bin/env bash
# One-line statusline for the autopilot hub. Run from project root.
# Colour via paint.sh (shared with lanes.sh); always coloured, statusline is not a tty.
# Precedence: STOP file > slots non-empty (working, even with no tick loop) > tick alive + open steps (tick running) > tick alive, 0 open (idle) > no tick loop (stopped; test-mandated, so idle is only reachable with a live tick).
D="$(cd "$(dirname "$0")" && pwd)"
. "$D/paint.sh"; COLOR=1
mkdir -p .autopilot
s=$(bash "$D/state.sh" 2>>.autopilot/hubline.err) || s='{}'
[ -e .autopilot/STOP ] && { paint r '■ stopped'; exit 0; }
u=$(jq -r '"5h \(.usage.five.pct // 0 | floor)%"' <<<"$s")
n=$(jq '.running|length' <<<"$s")
tick=$(jq '.tick!=null' <<<"$s")
if [ "$n" -gt 0 ]; then
  d=$(jq -r '.running[0].desc // "" | .[0:30]' <<<"$s")
  paint y "⏳ working · $n agents · $d · $u"
elif [ "$tick" = true ]; then
  open=$(grep -cE '^[[:space:]]*([0-9]+|[a-z])\. \[ \]' todo.md 2>/dev/null)
  if [ "${open:-0}" -gt 0 ]; then paint y "⏳ tick running · $u"
  else paint g "● idle · 0 open · $u"; fi
else
  paint r '■ stopped'
fi
