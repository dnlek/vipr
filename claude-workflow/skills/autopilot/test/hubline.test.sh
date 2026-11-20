#!/usr/bin/env bash
# hubline.sh against fixture project dirs (pgrep stubbed via PATH)
set -u
H="$(cd "$(dirname "$0")/.." && pwd)/hubline.sh"
fail=0
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
printf '#!/bin/sh\n[ -n "${FAKE_ET:-}" ] && { echo "  $FAKE_ET"; exit 0; }\nexit 1\n' > "$T/bin/ps"; chmod +x "$T/bin/ps"
printf '#!/bin/sh\n[ -n "${FAKE_TICK:-}" ] && { echo 123; exit 0; }\nexit 1\n' > "$T/bin/pgrep"; chmod +x "$T/bin/pgrep"
# fx <name>: fresh project with 2 open steps + usage 62%
fx() {
  local d="$T/$1"; mkdir -p "$d/.autopilot"; cd "$d" || exit 1
  printf '# todo\n## Plan\n1. [ ] **#1 — x** (M)\n   a. [ ] **A** (S; sonnet): a\n   b. [ ] **B** (S; sonnet): b\n' > todo.md
  printf '{"five_hour":{"utilization":0.62,"resetsAt":%s}}\n' "$(( $(date +%s) + 3600 ))" > .autopilot/usage.json
}
run() { PATH="$T/bin:$PATH" bash "$H" | sed 's/\x1b\[[0-9;]*m//g'; }
chk() { case "$2" in *"$3"*) echo "ok - $1";; *) echo "FAIL - $1: got '$2' want '*$3*'"; fail=1;; esac; }

fx work
printf '[{"id":"1","desc":"coder: add the very long description of thing","since":1}]\n' > .autopilot/slots.json
o=$(FAKE_TICK=1 run)
chk working "$o" " working · 1 agents · coder: add the very long desc"
chk work5h "$o" "5h 62%"
chk next-id "$o" "⏭#"
l1=$(head -1 <<<"$o")
[ ${#l1} -le 80 ] && echo "ok - len" || { echo "FAIL - len ${#l1}"; fail=1; }
# lanes: 2 running + 5 queued -> 4 lane lines (2 empty), queue line with +2
fx lanes
printf '[{"id":"a","desc":"code-writer: one","since":%s},{"id":"b","desc":"code-writer: two","since":%s}]\n' "$(( $(date +%s) - 150 ))" "$(date +%s)" > .autopilot/slots.json
printf '1. [ ] **#1 — x** (M)\n' > todo.md
for k in a b c d e; do printf '   %s. [ ] **S%s** (S; sonnet): x\n' "$k" "$k" >> todo.md; done
o=$(FAKE_TICK=1 run)
n=$(grep -c '^│' <<<"$o"); [ "$n" = 4 ] && echo "ok - 4 lanes" || { echo "FAIL - lanes $n"; fail=1; }
n=$(grep -c '^│ ·$' <<<"$o"); [ "$n" = 2 ] && echo "ok - 2 empty" || { echo "FAIL - empty $n"; fail=1; }
chk lane-desc "$o" "│ code-writer: one · 2m"
chk queue-line "$o" '⏭ next: #1 a "Sa" (S; sonnet) · #1 b "Sb" (S; sonnet) · +3 more'
case "$o" in *⛔*) echo "FAIL - no blocked line expected"; fail=1;; *) echo "ok - no blocked";; esac
# spinner: HUBLINE_NOW 1s apart -> different frame; lane elapsed 3m12s
rn() { HUBLINE_NOW=$1 FAKE_TICK=1 run | head -1 | cut -d' ' -f1; }
f1=$(rn 1000); f2=$(rn 1001)
[ -n "$f1" ] && [ "$f1" != "$f2" ] && echo "ok - spinner frame differs" || { echo "FAIL - spinner '$f1' '$f2'"; fail=1; }
fx el; printf '[{"id":"a","desc":"coder: x","since":%s}]\n' "$(( 5000 - 192 ))" > .autopilot/slots.json
chk elapsed "$(HUBLINE_NOW=5000 FAKE_TICK=1 run)" "│ coder: x · 3m12s"
chk elapsed-hours "$(HUBLINE_NOW=$(( 5000 + 3600 - 192 )) FAKE_TICK=1 run)" "│ coder: x · 1h0m0s"
fx idle1; echo '[]' > .autopilot/slots.json; printf '1. [x] **#1 — x** (M)\n' > todo.md
for t in 1000 1001; do case $(HUBLINE_NOW=$t FAKE_TICK=1 run | head -1) in "● idle"*) echo "ok - idle static $t";; *) echo "FAIL - idle animated $t"; fail=1;; esac; done
n=$(FAKE_TICK=1 run | wc -l); [ "$n" = 2 ] && echo "ok - idle 2 lines (status + hint)" || { echo "FAIL - idle lines $n"; fail=1; }
fx stop1; touch .autopilot/STOP
n=$(FAKE_TICK=1 run | wc -l); [ "$n" = 1 ] && echo "ok - stopped 1 line" || { echo "FAIL - stopped lines $n"; fail=1; }
fx tick; echo '[]' > .autopilot/slots.json
chk tick "$(FAKE_TICK=1 run)" " tick running · 5h 62%"
case $(FAKE_TICK=1 run | head -1) in [⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]" tick"*) echo "ok - spinner prefix";; *) echo "FAIL - spinner prefix"; fail=1;; esac
# tick elapsed: ps stub reports tick age; STATE_NOW/HUBLINE_NOW pin the clock
chk tick-elapsed "$(FAKE_ET=192 STATE_NOW=5000 HUBLINE_NOW=5000 FAKE_TICK=1 run)" " tick running · 3m12s · 5h 62%"
chk tick-elapsed-hours "$(FAKE_ET=3600 STATE_NOW=9000 HUBLINE_NOW=9000 FAKE_TICK=1 run)" " tick running · 1h0m0s · 5h 62%"
case $(FAKE_TICK=1 run) in *" · "[0-9]*[ms]" · 5h"*) echo "FAIL - elapsed without since"; fail=1;; *) echo "ok - no since, no elapsed";; esac
# state.sh tick.since: ps stub -> now - etimes; no pid -> tick null
S="$(cd "$(dirname "$H")" && pwd)/state.sh"
v=$(FAKE_ET=192 STATE_NOW=5000 FAKE_TICK=1 PATH="$T/bin:$PATH" bash "$S" | jq -c .tick.since); [ "$v" = 4808 ] && echo "ok - state tick.since" || { echo "FAIL - state since $v"; fail=1; }
v=$(FAKE_TICK=1 PATH="$T/bin:$PATH" bash "$S" | jq -c .tick.since); [ "$v" = null ] && echo "ok - state since null w/o ps" || { echo "FAIL - state since $v"; fail=1; }
v=$(PATH="$T/bin:$PATH" bash "$S" | jq -c .tick); [ "$v" = null ] && echo "ok - state tick null w/o pid" || { echo "FAIL - state tick $v"; fail=1; }
fx stop; touch .autopilot/STOP
chk stopped "$(FAKE_TICK=1 run)" "■ stopped"
fx idle
chk no-loop "$(run)" "■ no loop: run autopilot"
fx stopfile; touch .autopilot/STOP
chk stop-file "$(run)" "■ stopped (STOP file: rm .autopilot/STOP)"
fx deadpid; echo 999999 > .autopilot/loop.pid
chk dead-pid-no-loop "$(FAKE_TICK=1 run)" "■ no loop: run autopilot"
fx livepid; echo $$ > .autopilot/loop.pid
chk live-pid "$(run)" " tick running · 5h 62%"
fx gatedidle; echo '[]' > .autopilot/slots.json; echo $$ > .autopilot/loop.pid
printf '1. [ ] **#1 — x** (M)\n   a. [ ] **G** (S; sonnet): needs user\n' > todo.md
echo '12:00 nothing runnable: 1 gated, 0 waiting' > .autopilot/why-idle
o=$(run)
chk idle-nothing-runnable "$o" "● idle · nothing runnable: gated"
chk idle-approve "$o" "→ /approve"
chk idle-last-tick "$o" "last tick: nothing runnable: 1 gated"
fx aliveworking; echo $$ > .autopilot/loop.pid
printf '[{"id":"1","desc":"coder: x","since":1}]\n' > .autopilot/slots.json
chk alive-working "$(run)" " working · 1 agents · coder: x · 5h 62%"
fx slotsnotick
printf '[{"id":"1","desc":"coder: x","since":1}]\n' > .autopilot/slots.json
chk slots-no-tick "$(run)" " working · 1 agents · coder: x · 5h 62%"
fx stopnotick; touch .autopilot/STOP
chk stop-no-tick "$(run)" "■ stopped"
fx nulldesc
printf '[{"id":"1","since":1}]\n' > .autopilot/slots.json
chk null-desc "$(FAKE_TICK=1 run 2>&1)" " working · 1 agents ·  · 5h 62%"
fx staterr; mkdir -p "$T/badbin"; cp "$T/bin/pgrep" "$T/badbin/"
printf '#!/bin/sh\necho boom >&2; exit 1\n' > "$T/badbin/jq"; chmod +x "$T/badbin/jq"
PATH="$T/badbin:$PATH" bash "$H" >/dev/null 2>&1
chk state-err-logged "$(cat .autopilot/hubline.err 2>/dev/null)" "boom"
fx link; printf '[{"id":"1","desc":"c: x","since":1}]\n' > .autopilot/slots.json
o=$(FAKE_TICK=1 run); case "$o" in *$'\e]8;;'*) echo "FAIL - link without ui.url"; fail=1;; *) echo "ok - no ui.url, no link";; esac
chk hint "$o" "stop: touch .autopilot/STOP · wake: touch .autopilot/WAKE · force: touch .autopilot/FORCE · queue: click ⏭"
echo http://127.0.0.1:8123 > .autopilot/ui.url
o=$(FAKE_TICK=1 run); chk osc8 "$o" $'\e]8;;http://127.0.0.1:8123'
# blocked breakdown: 4 queued, 3 gated + 1 waits + 1 failed review
fx blk; echo '[]' > .autopilot/slots.json
{ printf '1. [ ] **#1 — x** (M)\n'
  for k in a b c d; do printf '   %s. [ ] **Q%s** (S; sonnet): x\n' "$k" "$k"; done
  printf '   e. [ ] **W** (S; sonnet; needs a): x\n'
  for k in f g h; do printf '   %s. [ ] **G%s** (S; sonnet): needs user\n' "$k" "$k"; done
  printf '   i. [~] **R** (S; sonnet): x\n'; } > todo.md
o=$(FAKE_TICK=1 run)
chk blk-reasons "$o" "⛔ 5 blocked: 1 failed review · 3 gated (needs approval) · 1 waits on a"
chk blk-approve "$o" "→ /approve"
chk blk-unblock "$o" "/unblock"
chk queue-more "$o" "+2 more"
o=$(FAKE_TICK=1 run); case "$o" in *$'\e]8;;'*) echo "FAIL - blocked link without ui.url"; fail=1;; *) echo "ok - blocked no ui.url, no link";; esac
echo http://127.0.0.1:8123 > .autopilot/ui.url
o=$(PATH="$T/bin:$PATH" FAKE_TICK=1 bash "$H")
chk blk-link "$o" $'\e]8;;http://127.0.0.1:8123#blocked\e\\⛔ 5 blocked'
chk queue-link "$o" $'\e]8;;http://127.0.0.1:8123#queue'
# picked.json + empty slots -> lanes with id/name/age, not in queue; no file -> unchanged
fx pk; echo '[]' > .autopilot/slots.json
printf '1. [ ] **#1 — x** (M)\n' > todo.md
printf '   a. [ ] **Merge origin/main** (approved 2026-11-19) (S; sonnet): x\n   b. [ ] **Second** (S; sonnet): x\n   c. [ ] **Third** (S; sonnet): x\n' >> todo.md
o0=$(FAKE_TICK=1 run)
printf '[{"id":"#1 a","name":"Merge origin/main","since":%s},{"id":"#1 b","name":"Second","since":%s}]\n' "$(( 5000 - 240 ))" 5000 > .autopilot/picked.json
o=$(HUBLINE_NOW=5000 FAKE_TICK=1 run)
chk picked-lane1 "$o" "│ #1 a Merge origin/main · 4m0s"
chk picked-lane2 "$o" "│ #1 b Second · 0s"
n=$(grep -c '^│ ·$' <<<"$o"); [ "$n" = 2 ] && echo "ok - picked 2 placeholders" || { echo "FAIL - picked placeholders $n"; fail=1; }
case "$o" in *'"Second"'*|*'#1 a "'*) echo "FAIL - picked still queued"; fail=1;; *) echo "ok - picked not in queue";; esac
case "$o" in *"(approved"*) echo "FAIL - approved leaked"; fail=1;; *) echo "ok - no (approved";; esac
rm .autopilot/picked.json; [ "$(FAKE_TICK=1 run | grep -c '^│ ·$')" = 4 ] && echo "ok - no picked file: 4 placeholders" || { echo "FAIL - no picked"; fail=1; }
exit $fail
