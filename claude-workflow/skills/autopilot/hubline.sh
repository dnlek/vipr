#!/usr/bin/env bash
# One-line statusline for the autopilot hub. Run from project root.
# Colour via paint.sh (shared with lanes.sh); always coloured, statusline is not a tty.
# Precedence: STOP file > slots non-empty (working, even with no tick loop) > tick alive + open steps (tick running) > tick alive, 0 open (idle) > no tick loop (stopped; test-mandated, so idle is only reachable with a live tick).
D="$(cd "$(dirname "$0")" && pwd)"
. "$D/paint.sh"; COLOR=1
mkdir -p .autopilot
s=$(bash "$D/state.sh" 2>>.autopilot/hubline.err) || s='{}'
[ -e .autopilot/STOP ] && { paint r '■ stopped (STOP file: rm .autopilot/STOP)'; exit 0; }
now=${HUBLINE_NOW:-$(date +%s)}
# duration formatter (jq def, prepended to programs): 45s, 3m12s, 1h0m0s
FMT='def fmt: if . < 60 then "\(.)s" elif . < 3600 then "\(./60|floor)m\(.%60)s" else "\(./3600|floor)h\(.%3600/60|floor)m\(.%60)s" end; '
u=$(jq -r '"5h \(.usage.five.pct // 0 | floor)%"' <<<"$s")
n=$(jq '.running|length' <<<"$s")
# loop alive: loop.pid pid alive (kill -0); no pid file → pgrep fallback
alive=0
if [ -s .autopilot/loop.pid ]; then kill -0 "$(cat .autopilot/loop.pid)" 2>/dev/null && alive=1
elif pgrep -f '[a]utopilot' >/dev/null 2>&1; then alive=1; fi
# x: "✓<done today> ⏭<next id>", each part omitted when empty; done today = outcome rows (state.sh appends them to .done)
ok=$(jq '[.done[]?|select(.result!=null)]|length' <<<"$s")
nx=$(jq -r '.queue[0].id // empty' <<<"$s")
x=""; [ "${ok:-0}" -gt 0 ] && x="✓$ok"; [ -n "$nx" ] && x="${x:+$x }⏭$nx"; x="${x:+ · $x}"
# lanes: one line per slot (empty = "│ ·"), then queue (first 3 ids, +K) and blocked count
lanes() {
  jq -r --argjson now "$now" "$FMT"'
    (.slots // 4) as $k | (.running // []) as $r
    | (if ($r|length) == 0 then [(.picked // [])[] | .desc = "\(.id) \(.name // "")"] else $r end) as $r
    | range(0; $k) as $i
    | if $r[$i] then "│ \($r[$i].desc // "" | .[0:40]) · \(($now - ($r[$i].since // $now)) | fmt)" else "│ ·" end' <<<"$s"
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
# spinner frame advances with the clock (statusLine refreshInterval re-runs this); tick elapsed from state.sh .tick.since
frames=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏); sp=${frames[$(( now % ${#frames[@]} ))]}
el=$(jq -r --argjson now "$now" "$FMT"'if .tick.since then " · \(($now - .tick.since) | fmt)" else "" end' <<<"$s")
if [ "$n" -gt 0 ]; then
  d=$(jq -r '.running[0].desc // "" | .[0:30]' <<<"$s")
  paint y "$sp working · $n agents · $d$el · $u$x"
  lanes; hint
elif [ "$alive" = 1 ]; then
  qn=$(jq '(.queue // [])+(.picked // [])|length' <<<"$s")
  if [ "${qn:-0}" -gt 0 ]; then
    la=$(jq -r '.tick.last // empty | .[0:40]' <<<"$s"); paint y "$sp tick running$el${la:+ · $la} · $u"; lanes; hint
  else
    # top blocked reason (most common why) + fix; last tick denial from why-idle
    r=$(jq -r '[(.blocked // [])[].why] | if length==0 then empty else group_by(.) | max_by(length) | .[0] end' <<<"$s")
    w=$(cut -d' ' -f2- .autopilot/why-idle 2>/dev/null | head -1)
    r="${r:-$w}"
    if [ -z "$r" ]; then paint g "● idle · 0 open · $u$x"
    else
      case $r in gated*) f="/approve";; *) f="/unblock";; esac
      [ -z "$(jq -r '(.blocked // [])[0].why // empty' <<<"$s")" ] && f=""
      paint g "● idle · nothing runnable: $r${f:+ → $f}${w:+ · last tick: $w}"
    fi
    hint
  fi
else
  paint r '■ no loop: run autopilot'
fi
