#!/usr/bin/env bash
# Prints sensor names whose cooldown expired, one per line (no LLM). Run from project root.
# Rules: SKILL.md step 4 (cooldown) + 7a (yield multiplier). DUE_TODAY overrides today (tests).
A=.autopilot; SD=$(dirname "$(readlink -f "$0")")
cfg=$A/config.json; st=$A/state.json
[ -s $cfg ] && jq -e . $cfg >/dev/null 2>&1 || cfg=/dev/null
[ -s $st ] && jq -e . $st >/dev/null 2>&1 || st=/dev/null
url=$(jq -r '.url // empty' $cfg 2>/dev/null)
if [ -z "$url" ] && [ -s $A/ui.url ]; then
  u=$(head -1 $A/ui.url); curl -sf -m2 -o /dev/null "$u" 2>/dev/null && url=$u
fi
jq -rn --slurpfile c <(cat $cfg) --slurpfile s <(cat $st) \
  --arg head "$(git rev-parse HEAD 2>/dev/null)" --arg today "${DUE_TODAY:-$(date +%F)}" --arg url "$url" '
  def day: strptime("%Y-%m-%d") | mktime / 86400 | floor;
  ($c[0] // {}) as $c | ($s[0] // {}) as $s |
  ($c.sensors // {"index":"on-head-change","code":"on-head-change","ci":"on-head-change","self":"daily","todo":"daily","page":"daily","live":"daily","analytics":"daily","deps":"weekly","learn":"weekly"}) as $sens |
  ($c.yield // {"min_outcomes":5,"low":0.2,"high":0.6}) as $y |
  $sens | to_entries[] | select(.key as $k | ["index","learn"] | index($k) | not)
  | select(.key as $k | ($k=="page" or $k=="live") | not or $url != "")
  | .key as $k | .value as $mode | ($s.last[$k] // "") as $last
  | select(
      if $last == "" then true
      elif $mode == "on-head-change" then $last != $head
      else
        (if $mode == "weekly" then 7 else 1 end) as $base
        | ($s.yield[$k] // {}) as $yy
        | (if ($yy.n // 0) >= $y.min_outcomes then
             (if $yy.ema < $y.low then 4 elif $yy.ema > $y.high then 0.5 else 1 end) else 1 end) as $m
        | ([$base * $m, 1] | max) as $cool
        | ($today | day) - ($last | day) >= $cool
      end)
  | $k' | while read -r k; do  # only sensors with a script or md (repo override or shared), else sense.sh fails and $k stays due forever
  for f in "$A/sensors/$k" "$SD/sensors/$k"; do [ -e "$f.sh" ] || [ -e "$f.md" ] && { echo "$k"; break; }; done
done
