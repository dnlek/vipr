#!/usr/bin/env bash
# single loop: live foreign pid in loop.pid -> refuse (event, exit 0, pid file kept); stale pid -> start, pid file removed by owner on exit
src=$(dirname "$(readlink -f "$0")")/../autopilot.sh
cd "$(mktemp -d)" || exit 1; mkdir -p .autopilot
eval "$(sed -n '/^ev() {/p' "$src")"
guard=$(sed -n '/^op=\$(cat .autopilot\/loop.pid/,/^rm_pid() /p' "$src")
[ -n "$guard" ] || { echo "FAIL could not extract guard"; exit 1; }
HUB=1; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
run() { ( eval "$guard"; echo started ); }

sleep 30 & live=$!
echo $live > .autopilot/loop.pid; : > .autopilot/events.log
out=$(run); rc=$?
chk "(1) exit" "$rc" 0
chk "(1) no start" "$out" ""
grep -q "loop already running (pid $live)" .autopilot/events.log || { echo "FAIL (1) no event: $(cat .autopilot/events.log)"; f=1; }
chk "(1) pid kept" "$(cat .autopilot/loop.pid)" "$live"
kill $live 2>/dev/null; wait $live 2>/dev/null

sleep 0 & dead=$!; wait $dead
echo $dead > .autopilot/loop.pid; : > .autopilot/events.log
out=$(run); rc=$?
chk "(2) exit" "$rc" 0
chk "(2) starts" "$out" started
grep -q "already running" .autopilot/events.log && { echo "FAIL (2) refused on stale pid"; f=1; }

sleep 30 & live=$!
echo $live > .autopilot/loop.pid; : > .autopilot/events.log
out=$(AP_RELOAD=1; eval "$guard"; echo started; cat .autopilot/loop.pid); rc=$?
chk "(3) reload exit" "$rc" 0
chk "(3) reload starts, pid is ours" "$out" "started
$$"
grep -q "already running" .autopilot/events.log && { echo "FAIL (3) reload refused"; f=1; }

echo $live > .autopilot/loop.pid; : > .autopilot/events.log
out=$(AP_RELOAD= run); rc=$?
chk "(4) empty AP_RELOAD exit" "$rc" 0
chk "(4) empty AP_RELOAD refused" "$out" ""
grep -q "loop already running (pid $live)" .autopilot/events.log || { echo "FAIL (4) no event"; f=1; }
kill $live 2>/dev/null; wait $live 2>/dev/null

[ $f = 0 ] && echo "singleloop: ok"
exit $f
