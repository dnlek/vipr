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
# x: "✓<done today> ⏭<next id>", each part omitted when empty; done today = outcome rows (state.sh appends them to .done)
ok=$(jq '[.done[]?|select(.result!=null)]|length' <<<"$s")
nx=$(jq -r '.queue[0].id // empty' <<<"$s")
x=""; [ "${ok:-0}" -gt 0 ] && x="✓$ok"; [ -n "$nx" ] && x="${x:+$x }⏭$nx"; x="${x:+ · $x}"
# lanes: one line per slot (empty = "│ ·"), then queue (first 3 ids, +K) and blocked count
lanes() {
  jq -r --argjson now "$(date +%s)" '
    (.slots // 4) as $k | (.running // []) as $r
    | range(0; $k) as $i
    | if $r[$i] then "│ \($r[$i].desc // "" | .[0:40]) · \((($now - ($r[$i].since // $now)) / 60 | floor))m" else "│ ·" end' <<<"$s"
  jq -r '(.queue // []) as $q | (.blocked // []) as $b
    | (if ($q|length) > 0 then "⏭ next: \([$q[0:2][] | "\(.id) \"\(.name // "" | .[0:24])\"\(if (.meta // "?") != "?" then " \u001b[2m(\(.meta))\u001b[0m" else "" end)"] | join(" · "))\(if ($q|length) > 2 then " · +\(($q|length) - 2) more" else "" end)" else empty end),
      (if ($b|length) > 0 then
        ([$b[].why] | group_by(.) | map("\(length) \(.[0])") | join(" · ")) as $r
        | ([$b[].why | if startswith("gated") then "/approve" else "/unblock" end] | unique | join(" · ")) as $h
        | "⛔ \($b|length) blocked: \($r) → \($h)" else empty end)' <<<"$s" | while IFS= read -r l; do
    case $l in "⏭ next:"*) link "$l" queue;; "⛔"*) link "$l" blocked;; *) printf '%s\n' "$l";; esac
  done
}
# link <text>: OSC 8 hyperlink to the hub UI (.autopilot/ui.url, written by autopilot.sh hub); no file → plain text
url=$(head -1 .autopilot/ui.url 2>/dev/null)
link() { if [ -n "$url" ]; then printf '\033]8;;%s\033\\%s\033]8;;\033\\\n' "$url${2:+#$2}" "$1"; else printf '%s\n' "$1"; fi; }
hint() { paint d "stop: touch .autopilot/STOP · wake: touch .autopilot/WAKE · force: touch .autopilot/FORCE · queue: click $(link '⏭' | tr -d '\n')"; }
if [ "$n" -gt 0 ]; then
  d=$(jq -r '.running[0].desc // "" | .[0:30]' <<<"$s")
  paint y "⏳ working · $n agents · $d · $u$x"
  lanes; hint
elif [ "$tick" = true ]; then
  open=$(grep -cE '^[[:space:]]*([0-9]+|[a-z])\. \[ \]' todo.md 2>/dev/null)
  if [ "${open:-0}" -gt 0 ]; then paint y "⏳ tick running · $u"; lanes; hint
  else paint g "● idle · 0 open · $u$x"; hint; fi
else
  paint r '■ stopped'
fi
