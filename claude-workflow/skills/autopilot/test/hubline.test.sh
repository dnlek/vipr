#!/usr/bin/env bash
# hubline.sh against fixture project dirs (pgrep stubbed via PATH)
set -u
H="$(cd "$(dirname "$0")/.." && pwd)/hubline.sh"
fail=0
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
printf '#!/bin/sh\n[ -n "${FAKE_TICK:-}" ] && echo 123\nexit 0\n' > "$T/bin/pgrep"; chmod +x "$T/bin/pgrep"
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
[ ${#o} -le 80 ] && echo "ok - len" || { echo "FAIL - len ${#o}"; fail=1; }
fx tick; echo '[]' > .autopilot/slots.json
chk tick "$(FAKE_TICK=1 run)" "⏳ tick running · 5h 62%"
fx stop; touch .autopilot/STOP
chk stopped "$(FAKE_TICK=1 run)" "■ stopped"
fx idle
chk no-tick-stopped "$(run)" "■ stopped"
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
exit $fail
