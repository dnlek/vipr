#!/usr/bin/env bash
# why_idle: denied line -> rule to add; nothing runnable; same text twice -> one event
src=$(dirname "$(readlink -f "$0")")/../autopilot.sh; AP_DIR=$(dirname "$src")
cd "$(mktemp -d)" || exit 1; mkdir -p .autopilot/gates
eval "$(sed -n '/^ev() {/p;/^why_idle() {/,/^}/p' "$src")"
unset pk lastpk pkn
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

# step 14: wider denial match -> permission packet for the picked step
rm -rf .autopilot/gates .autopilot/events.log; mkdir -p .autopilot/gates; lastwhy=; lastpk=; pkn=0
printf '· `spike` and `node scripts/spike.mjs` denied (approval required)\n' > raw
pk="#11 g"; why_idle raw "AUTOPILOT: IDLE" "$pk"
grep -q '^kind: permission' .autopilot/gates/11-g.md 2>/dev/null || { echo "FAIL wide denial packet"; f=1; }
grep -q 'node scripts/spike.mjs' .autopilot/gates/11-g.md 2>/dev/null || { echo "FAIL wide denial cmd"; f=1; }
grep -q '^evidence: denied `' .autopilot/gates/11-g.md 2>/dev/null || { echo "FAIL denial evidence"; f=1; }

# same step picked twice, no progress -> packet + exactly one idle: event
rm -rf .autopilot/gates .autopilot/events.log; mkdir -p .autopilot/gates; lastwhy=; lastpk=; pkn=0
: > raw; pk="#12 a"
why_idle raw "AUTOPILOT: IDLE" "$pk"
[ -e .autopilot/gates/12-a.md ] && { echo "FAIL packet after 1 pick"; f=1; }
why_idle raw "AUTOPILOT: IDLE" "$pk"; why_idle raw "AUTOPILOT: IDLE" "$pk"
grep -q '^kind: needs user' .autopilot/gates/12-a.md 2>/dev/null || { echo "FAIL stuck packet"; f=1; }
chk "stuck one event" "$(grep -c 'idle: .*stuck' .autopilot/events.log)" 1

# different step each tick, no denial -> no packet
rm -rf .autopilot/gates .autopilot/events.log; mkdir -p .autopilot/gates; lastwhy=; lastpk=; pkn=0
pk="#13 a"; why_idle raw "AUTOPILOT: WORKED" "$pk"; pk="#14 a"; why_idle raw "AUTOPILOT: WORKED" "$pk"
chk "no packet on progress" "$(ls .autopilot/gates | wc -l)" 0

# step 15: stop_real = STOP file or branch mismatch only
eval "$(sed -n '/^stop_real() {/,/^}/p' "$src")"
git init -q -b autopilot/t . 2>/dev/null; git -c user.email=t@t -c user.name=t commit -q --allow-empty -m i
rm -f .autopilot/STOP .autopilot/branch
stop_real && { echo "FAIL stop_real: no STOP file, autopilot/ branch"; f=1; }
touch .autopilot/STOP; stop_real || { echo "FAIL stop_real: STOP file"; f=1; }
rm -f .autopilot/STOP; git switch -q -c feat; echo main > .autopilot/branch
stop_real || { echo "FAIL stop_real: branch mismatch"; f=1; }
echo feat > .autopilot/branch
stop_real && { echo "FAIL stop_real: branch matches record"; f=1; }

# step 17a: only real commands are denials; no packet for an [x] step
rm -rf .autopilot/gates .autopilot/events.log .autopilot/why-idle; mkdir -p .autopilot/gates; lastwhy=; lastpk=; pkn=0
printf 'denied: starved\n' > raw; pk="#6 a"
why_idle raw "AUTOPILOT: WORKED" "$pk"
chk "prose no packet" "$(ls .autopilot/gates | wc -l)" 0
[ -e .autopilot/events.log ] && grep -q 'idle:' .autopilot/events.log && { echo "FAIL prose raised event"; f=1; }
printf 'denied: pytest\n' > raw; why_idle raw "AUTOPILOT: WORKED" "$pk"
[ -e .autopilot/gates/6-a.md ] || { echo "FAIL real cmd packet"; f=1; }
rm -rf .autopilot/gates; mkdir -p .autopilot/gates; lastwhy=; printf -- '- [x] **#6 a** done\n' > todo.md
why_idle raw "AUTOPILOT: WORKED" "$pk"
chk "done step no packet" "$(ls .autopilot/gates | wc -l)" 0
rm -f todo.md

# #23 d: Blocked text without a command -> ask carries the Blocked text, not "denied `step"
rm -rf .autopilot/gates; mkdir -p .autopilot/gates; lastwhy=; lastpk=; pkn=0
printf 'approval required\n' > raw; pk="#8 b"
why_idle raw $'AUTOPILOT: IDLE\nBlocked: needs the staging API key from ops' "$pk"
grep -q '^ask: Step #8 b was blocked: needs the staging API key from ops: rewrite or skip?' .autopilot/gates/8-b.md 2>/dev/null || { echo "FAIL blocked ask"; f=1; }
grep -q 'denied `step' .autopilot/gates/8-b.md 2>/dev/null && { echo "FAIL blocked ask says denied step"; f=1; }
grep -q '^evidence: blocked while running step #8 b' .autopilot/gates/8-b.md 2>/dev/null || { echo "FAIL blocked evidence"; f=1; }

# #23 e: only command-like backticked tokens; no word-before-"denied" guess; no path rules
t23() { rm -rf .autopilot/gates; mkdir -p .autopilot/gates; lastwhy=; lastpk=; pkn=0; printf '%s\n' "$1" > raw; pk="#9 e"; why_idle raw "AUTOPILOT: IDLE" "$pk"; }
t23 'Bash has been denied'
[ -e .autopilot/gates/9-e.md ] && grep -q '^kind: needs user' .autopilot/gates/9-e.md || { echo "FAIL has been denied: needs-user packet"; f=1; }
grep -qi 'been' .autopilot/gates/9-e.md && { echo "FAIL been packet"; f=1; }
t23 'permission denied for `cooking-converter/turkey-size-calculator`'
grep -q '^kind: needs user' .autopilot/gates/9-e.md 2>/dev/null || { echo "FAIL page path needs user"; f=1; }
grep -q 'turkey-size' .autopilot/gates/9-e.md && { echo "FAIL page path in packet"; f=1; }
t23 'executor was denied `node scripts/pull-page.mjs`'
grep -q '^kind: permission' .autopilot/gates/9-e.md 2>/dev/null || { echo "FAIL real cmd kind"; f=1; }
grep -q 'node scripts/pull-page.mjs' .autopilot/gates/9-e.md 2>/dev/null || { echo "FAIL real cmd rule"; f=1; }
grep -q 'Bash(cooking' .autopilot/gates/9-e.md && { echo "FAIL path rule"; f=1; }

# perms.sh --text: classifier over stdin
chk "perms --text" "$(printf 'denied `node scripts/a.mjs`, `cooking/x-y`, `du -h`, `been`\n' | bash "$AP_DIR/perms.sh" --text | tr '\n' '|')" 'Bash(node scripts/a.mjs *)|Bash(du *)|'

[ $f = 0 ] && echo "whyidle: ok"; exit $f
