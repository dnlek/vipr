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
# sense lane: stub claude/due.sh/sense.sh in a copy of the skill dir; one sense call per pass
cp -r "$(dirname "$A")" "$T/skill"; A2="$T/skill/autopilot.sh"
git init -q -b main . 2>/dev/null  # loop refuses detached/no branch
export CALLS="$T/calls"
cat > bin/claude <<'C'
#!/usr/bin/env bash
printf '%s\n' "$2" >> "$CALLS"
C
sense_case() {  # $1 due output, $2 sense.sh output, $3 usage.json -> prints sense claude calls
  : > "$CALLS"
  printf '#!/usr/bin/env bash\n%s\n' "printf '%s' '$1'" > "$T/skill/due.sh"
  printf '#!/usr/bin/env bash\necho "$1" >> "%s/sensed"\necho "%s"\n' "$T" "$2" > "$T/skill/sense.sh"
  echo "$3" > .autopilot/usage.json; rm -f "$T/sensed" .autopilot/slots.json
  PLAIN=1 PATH="$T/bin:$PATH" ONCE=1 ON_IDLE=quit BRANCH=current timeout 30 bash "$A2" >"$T/run.log" 2>&1
  grep -c '^/autopilot sense' "$CALLS"
}
[ "$(sense_case code 'static 0' '{}')" = 0 ]; ok $? "sense: static 0 -> no claude call"
[ "$(cat "$T/sensed")" = code ]; ok $? "sense: sense.sh got the due name"
[ "$(sense_case code llm '{}')" = 1 ] && grep -qx '/autopilot sense code' "$CALLS"; ok $? "sense: llm -> one /autopilot sense code"
[ "$(sense_case 'code
page' 'static 2' '{}')" = 1 ]; ok $? "sense: two due -> only the first, one call"
[ "$(sense_case '' llm '{}')" = 0 ] && [ ! -e "$T/sensed" ]; ok $? "sense: nothing due -> none"
[ "$(sense_case code llm "{\"five_hour\":{\"utilization\":0.99,\"resetsAt\":$(( $(date +%s) + 3600 ))}}")" = 0 ]; ok $? "sense: usage over cap -> none"
# tidy + gitscan: each once per pass; same gitscan line twice -> one event. 2 passes: claude stub WORKED, 2nd call touches STOP
printf '#!/usr/bin/env bash\nexit 0\n' > bin/sleep; chmod +x bin/sleep
printf '#!/usr/bin/env bash\necho x >> "%s/tidy.n"\necho "3 changes"\n' "$T" > "$T/skill/tidy.sh"
printf '#!/usr/bin/env bash\necho x >> "%s/gs.n"\necho "dirty: 20 files, oldest 30h"\n' "$T" > "$T/skill/gitscan.sh"
printf '#!/usr/bin/env bash\necho x >> "%s/cl.n"\n[ "$(wc -l < "%s/cl.n")" -ge 2 ] && touch .autopilot/STOP\necho '"'"'{"type":"result","result":"AUTOPILOT: WORKED"}'"'"'\n' "$T" "$T" > bin/claude
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/skill/due.sh"
rm -f "$T"/*.n .autopilot/STOP .autopilot/events.log .autopilot/slots.json; echo '{}' > .autopilot/usage.json
HUB=1 PLAIN=1 PATH="$T/bin:$PATH" ON_IDLE=quit BRANCH=current timeout 30 bash "$A2" >"$T/run.log" 2>&1
[ "$(wc -l < "$T/cl.n")" = 2 ] && [ "$(wc -l < "$T/tidy.n")" = 2 ] && [ "$(wc -l < "$T/gs.n")" = 2 ]; ok $? "tidy+gitscan: once per pass (2 passes)"
[ "$(grep -c 'tidy: 3 changes' .autopilot/events.log)" = 2 ]; ok $? "tidy: event each pass with changes"
[ "$(grep -c 'dirty: 20 files' .autopilot/events.log)" = 1 ]; ok $? "gitscan: same line twice -> one event"
rm -f .autopilot/STOP
P=$((20000 + RANDOM % 20000))
bash "$A" ui --port "$P" > ui.out 2>&1 & UP=$!
for _ in $(seq 20); do grep -q 'key=' ui.out && break; sleep 0.3; done
grep -q '?key=' ui.out; ok $? "ui prints url with ?key="
# #23 d: allow.txt rule in every claude -p argv; permgate "gated" line -> one "permission needed" event
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >> "%s/argv"\necho '"'"'{"type":"result","result":"AUTOPILOT: WORKED"}'"'"'\n' "$T" > bin/claude
printf '#!/usr/bin/env bash\necho "gated #1 a"\n' > "$T/skill/permgate.sh"
printf '#!/usr/bin/env bash\nprintf code\n' > "$T/skill/due.sh"; printf '#!/usr/bin/env bash\necho llm\n' > "$T/skill/sense.sh"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/skill/tidy.sh"; printf '#!/usr/bin/env bash\nexit 0\n' > "$T/skill/gitscan.sh"
echo 'Bash(du *)' > .autopilot/allow.txt; mkdir -p .autopilot/commands; echo x > .autopilot/commands/merge.md
rm -f "$T/argv" .autopilot/events.log .autopilot/STOP; echo '{}' > .autopilot/usage.json
HUB=1 PLAIN=1 PATH="$T/bin:$PATH" ONCE=1 ON_IDLE=quit BRANCH=current timeout 30 bash "$A2" >"$T/run.log" 2>&1
[ "$(wc -l < "$T/argv")" -ge 3 ] && [ "$(grep -c 'Bash(du \*)' "$T/argv")" = "$(wc -l < "$T/argv")" ]; ok $? "allow.txt rule in every claude -p argv ($(wc -l < "$T/argv") calls)"
grep -q 'mcp__plugin_playwright_playwright__browser_navigate' <(grep '^-p /autopilot sense' "$T/argv"); ok $? "sense call keeps playwright tools"
[ "$(grep -c 'permission needed: #1 a' .autopilot/events.log)" = 1 ]; ok $? "permgate gated line -> one permission needed event"
HR=$(grep -m1 '^  hub_rules="' "$A")
[ -n "$HR" ] && ! grep -qF 'offer /approve' <<<"$HR" && ! grep -qF 'settings.json' <<<"$HR" && grep -qF 'Never tell the user to run' <<<"$HR"; ok $? "hub_rules: runs flows, never offers /approve or settings.json"
grep -qF 'Do not commit' <<<"$HR" && grep -qF 'Edit' <<<"$HR" && ! grep -qF 'multiSelect): Commit /' <<<"$HR"; ok $? "hub_rules: commit packet -> Approve / Edit / Do not commit"
AP="$(dirname "$A")/../approve/SKILL.md"
grep -qF 'kind: commit' "$AP" && grep -qF 'git commit -F' "$AP"; ok $? "approve SKILL: kind: commit + git commit -F"
exit $f
