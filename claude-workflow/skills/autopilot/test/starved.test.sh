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

# ids: A,B then B,A then A,B,C -> 2 events (reorder is not new)
st3() { local i; printf '{"slots":3,"running":[],"queue":[],"usage":{},"blocked":[' > state.json; i=0; for x in "$@"; do printf '%s{"id":"#%s","name":"n%s","why":"gated"}' "$([ $i -gt 0 ] && echo ,)" "$x" "$x" >> state.json; i=1; done; printf ']}\n' >> state.json; }
: > .autopilot/events.log; laststarved=; rm -f .autopilot/gates.later .autopilot/starved.seen
st3 1 2; eval "$blk"; st3 2 1; eval "$blk"; st3 1 2 3; eval "$blk"
chk "(d) new ids only" "$(cnt)" 2

# later expiry: yesterday reappears, today filtered, bare filtered
for L in "#1 a $(date -d yesterday +%F)|(i) yesterday|2" "#1 a $(date +%F)|(j) today|1" "#1 a|(k) bare|1"; do
  : > .autopilot/events.log; laststarved=; rm -f .autopilot/starved.seen; printf '%s\n' "${L%%|*}" > .autopilot/gates.later
  st2() { printf '{"slots":3,"running":[],"queue":[],"usage":{},"blocked":[{"id":"#1 a","name":"alpha","why":"gated"},{"id":"#2 b","name":"beta","why":"needs user"}]}\n' > state.json; }; st2
  eval "$blk"; n=${L#*|}; chk "later ${n%|*}" "$(grep -o 'starved ([0-9])' .autopilot/events.log)" "starved (${n##*|})"
done
rm -f .autopilot/gates.later
eval "$(sed -n '/^reask() {/,/^}/p' "$src")"
: > .autopilot/events.log; laststarved=; lastg=x; rm -f .autopilot/starved.seen .autopilot/asking .autopilot/reask.ts
st3 1 2; eval "$blk"; touch .autopilot/reask.ts; REASK_SEC=1800 reask 1; eval "$blk"
chk "(e) within REASK_SEC" "$(cnt)" 1
: > .autopilot/events.log; laststarved=; rm -f .autopilot/starved.seen .autopilot/reask.ts
eval "$blk"; REASK_SEC=0 reask 1; eval "$blk"
chk "(f) REASK_SEC=0 re-asks" "$(cnt)" 2
: > .autopilot/events.log; laststarved=; rm -f .autopilot/starved.seen .autopilot/reask.ts; touch .autopilot/asking
eval "$blk"; REASK_SEC=1800 reask 1; eval "$blk"
chk "(g) fresh asking blocks" "$(cnt)" 1
rm -f .autopilot/asking; laststarved=x; REASK_SEC=0 reask 0; chk "(h) 0 gates no clear" "$laststarved" x

[ $f = 0 ] && echo "starved: ok"
exit $f
