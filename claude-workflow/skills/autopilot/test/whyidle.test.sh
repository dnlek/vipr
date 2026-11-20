#!/usr/bin/env bash
# why_idle: denied line -> rule to add; nothing runnable; same text twice -> one event
src=$(dirname "$(readlink -f "$0")")/../autopilot.sh
cd "$(mktemp -d)" || exit 1; mkdir -p .autopilot/gates
eval "$(sed -n '/^ev() {/p;/^why_idle() {/,/^}/p' "$src")"
HUB=1; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }

printf '{"type":"user","content":"Permission denied: pytest tests/"}\n' > raw
why_idle raw "AUTOPILOT: IDLE" "1.a"
grep -q 'permission denied: pytest → add Bash(pytest \*) to .claude/settings.json' .autopilot/why-idle || { echo "FAIL denied text"; f=1; }
why_idle raw "AUTOPILOT: IDLE" "1.a"
chk "dedupe" "$(grep -c 'idle:' .autopilot/events.log)" 1

: > raw; touch .autopilot/gates/x.md
why_idle raw "AUTOPILOT: IDLE" none
grep -q 'nothing runnable: 1 gated, 0 waiting' .autopilot/why-idle || { echo "FAIL nothing runnable"; f=1; }
chk "second distinct" "$(grep -c 'idle:' .autopilot/events.log)" 2

why_idle raw "Blocked: needs API key" "1.a"
grep -q 'blocked: needs API key' .autopilot/why-idle || { echo "FAIL blocked"; f=1; }

[ $f = 0 ] && echo "whyidle: ok"; exit $f
