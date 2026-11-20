#!/usr/bin/env bash
# starved event: missing gates.later must not swallow output; gates.later filters; same set twice -> one event
src=$(dirname "$(readlink -f "$0")")/../autopilot.sh
real=$(dirname "$src")
cd "$(mktemp -d)" || exit 1; mkdir -p .autopilot sd
cp "$real/starved.sh" "$real/sched.sh" sd/
printf '%s\n' '{"slots":3,"running":[],"queue":[],"usage":{},"blocked":[{"id":"#1 a","name":"alpha","why":"gated"},{"id":"#2 b","name":"beta","why":"needs user"}]}' > state.json
printf '#!/usr/bin/env bash\ncat "$(dirname "$0")/../state.json"\n' > sd/state.sh
eval "$(sed -n '/^ev() {/p' "$src")"
blk=$(sed -n '/\[ -f "\$sd\/starved.sh" \]; then/,/^  fi$/p' "$src")
[ -n "$blk" ] || { echo "FAIL could not extract starved block"; exit 1; }
sd=sd; HUB=1; f=0; laststarved=
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
cnt() { grep -c 'starved (' .autopilot/events.log 2>/dev/null; }

rm -f .autopilot/gates.later .autopilot/events.log; : > .autopilot/events.log
eval "$blk"
grep -q 'starved (2): #1 a alpha \[approve\]; #2 b beta \[unblock\]' .autopilot/events.log || { echo "FAIL (a) no gates.later: $(cat .autopilot/events.log)"; f=1; }

: > .autopilot/events.log; laststarved=; printf '#1 a\n' > .autopilot/gates.later
eval "$blk"
grep -q 'starved (1): #2 b beta \[unblock\]' .autopilot/events.log || { echo "FAIL (b) gates.later: $(cat .autopilot/events.log)"; f=1; }

: > .autopilot/events.log; laststarved=; rm -f .autopilot/gates.later
eval "$blk"; eval "$blk"
chk "(c) dedupe" "$(cnt)" 1

[ $f = 0 ] && echo "starved: ok"
exit $f
