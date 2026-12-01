#!/usr/bin/env bash
# sense.sh <name>: run one sensor script in repo root (no LLM unless .md exists).
# Static -> .autopilot/sense/<name>.json (Seen removed), prints "static <n>".
# LLM    -> .autopilot/sense/<name>.out, prints "llm". Sets state.last.<name>.
set -u
n=${1:?usage: sense.sh <name>}; A=.autopilot; S=$A/state.json
here=$(dirname "$(readlink -f "$0")")
mkdir -p $A/sense; [ -f $S ] || echo '{}' > $S
md=""; sh=""
for d in $A/sensors "$here/sensors"; do
  [ -z "$md" ] && [ -f "$d/$n.md" ] && md=1
  [ -z "$sh" ] && [ -f "$d/$n.sh" ] && sh=$d/$n.sh
done
[ -n "$sh" ] || [ -n "$md" ] || { echo "no sensor $n" >&2; exit 1; }
out=""; [ -n "$sh" ] && out=$(timeout "${SENSE_TIMEOUT:-600}" bash "$sh" 2>&1)
if [ -n "$md" ]; then
  rm -f $A/sense/$n.json; printf '%s\n' "$out" > $A/sense/$n.out; res=llm
else
  jq -e 'type=="array"' >/dev/null 2>&1 <<<"$out" || out=$(jq -cn --arg n "$n" --arg e "$(head -1 <<<"$out" | cut -c1-120)" \
    '[{fp:("sensor-"+$n+"-broken"),kind:"bug",tag:"safe",impact:3,effort:2,confidence:0.9,where:("sensors/"+$n+".sh"),evidence:$e,fix:("fix or remove sensor script "+$n)}]')
  rm -f $A/sense/$n.out
  jq --slurpfile s $S '[.[] | select(.fp as $f | ($s[0].seen // []) | index($f) | not)]' <<<"$out" > $A/sense/$n.json
  res="static $(jq length $A/sense/$n.json)"
fi
mark=$(date +%F)
[ "$(jq -r --arg n "$n" '.sensors[$n] // ""' $A/config.json 2>/dev/null)" = on-head-change ] && mark=$(git rev-parse HEAD 2>/dev/null || echo "$mark")
jq --arg n "$n" --arg m "$mark" '.last[$n]=$m' $S > $S.tmp && mv $S.tmp $S
echo "$res"
