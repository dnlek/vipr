#!/usr/bin/env bash
# hubline.sh against fixture project dirs (pgrep stubbed via PATH)
set -u
H="$(cd "$(dirname "$0")/.." && pwd)/hubline.sh"
fail=0
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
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
chk working "$o" "⏳ working · 1 agents · coder: add the very long desc"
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
fx idle1; echo '[]' > .autopilot/slots.json; printf '1. [x] **#1 — x** (M)\n' > todo.md
n=$(FAKE_TICK=1 run | wc -l); [ "$n" = 2 ] && echo "ok - idle 2 lines (status + hint)" || { echo "FAIL - idle lines $n"; fail=1; }
fx stop1; touch .autopilot/STOP
n=$(FAKE_TICK=1 run | wc -l); [ "$n" = 1 ] && echo "ok - stopped 1 line" || { echo "FAIL - stopped lines $n"; fail=1; }
fx tick; echo '[]' > .autopilot/slots.json
chk tick "$(FAKE_TICK=1 run)" "⏳ tick running · 5h 62%"
fx stop; touch .autopilot/STOP
chk stopped "$(FAKE_TICK=1 run)" "■ stopped"
fx idle
chk no-loop "$(run)" "■ no loop: run autopilot"
fx stopfile; touch .autopilot/STOP
chk stop-file "$(run)" "■ stopped (STOP file: rm .autopilot/STOP)"
fx deadpid; echo 999999 > .autopilot/loop.pid
chk dead-pid-no-loop "$(FAKE_TICK=1 run)" "■ no loop: run autopilot"
fx livepid; echo $$ > .autopilot/loop.pid
chk live-pid "$(run)" "⏳ tick running"
fx gatedidle; echo '[]' > .autopilot/slots.json; echo $$ > .autopilot/loop.pid
printf '1. [ ] **#1 — x** (M)\n   a. [ ] **G** (S; sonnet): needs user\n' > todo.md
echo '12:00 nothing runnable: 1 gated, 0 waiting' > .autopilot/why-idle
o=$(run)
chk idle-nothing-runnable "$o" "● idle · nothing runnable: gated"
chk idle-approve "$o" "→ /approve"
chk idle-last-tick "$o" "last tick: nothing runnable: 1 gated"
fx aliveworking; echo $$ > .autopilot/loop.pid
printf '[{"id":"1","desc":"coder: x","since":1}]\n' > .autopilot/slots.json
chk alive-working "$(run)" "⏳ working · 1 agents · coder: x"
fx slotsnotick
printf '[{"id":"1","desc":"coder: x","since":1}]\n' > .autopilot/slots.json
chk slots-no-tick "$(run)" "⏳ working · 1 agents · coder: x · 5h 62%"
fx stopnotick; touch .autopilot/STOP
chk stop-no-tick "$(run)" "■ stopped"
fx nulldesc
printf '[{"id":"1","since":1}]\n' > .autopilot/slots.json
chk null-desc "$(FAKE_TICK=1 run 2>&1)" "⏳ working · 1 agents ·  · 5h 62%"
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
exit $fail
