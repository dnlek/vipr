#!/usr/bin/env bash
# autopilot.sh wiring: tasks/state/ui subcommands, slots.json cleared when a tick exits.
set -u
A="$(cd "$(dirname "$0")/.." && pwd)/autopilot.sh"
T=$(mktemp -d); trap 'rm -rf "$T"; kill $UP 2>/dev/null' EXIT; UP=
cd "$T"; mkdir -p .autopilot bin
cat > todo.md <<'M'
# todo
## Plan
1. [ ] **#1 — Thing** (M)
   a. [ ] **Runnable** (S; sonnet): do it
M
f=0; ok() { if [ "$1" = 0 ]; then echo "ok   $2"; else echo "FAIL $2"; f=1; fi; }
bash "$A" tasks 2>&1 | grep -q 'slot 1'; ok $? "tasks shows slot 1"
bash "$A" state | jq -e .slots >/dev/null; ok $? "state has .slots"
# fake claude: emits an Agent start, then exits (tick ends with agent in flight)
cat > bin/claude <<'C'
#!/usr/bin/env bash
echo '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t1","name":"Agent","input":{"subagent_type":"code-writer","description":"x"}}]}}'
sleep 1
C
chmod +x bin/claude
echo '{}' > .autopilot/usage.json
PATH="$T/bin:$PATH" ONCE=1 ON_IDLE=quit BRANCH=current timeout 30 bash "$A" >/dev/null 2>&1
[ "$(jq -c . .autopilot/slots.json 2>/dev/null)" = '[]' ]; ok $? "slots.json is [] after tick exit"
P=$((20000 + RANDOM % 20000))
bash "$A" ui --port "$P" > ui.out 2>&1 & UP=$!
for _ in $(seq 20); do grep -q 'key=' ui.out && break; sleep 0.3; done
grep -q '?key=' ui.out; ok $? "ui prints url with ?key="
exit $f
