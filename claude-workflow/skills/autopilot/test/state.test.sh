#!/usr/bin/env bash
# state.sh against a fixture project dir
set -eu
S="$(cd "$(dirname "$0")/.." && pwd)/state.sh"
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT; cd "$D"
mkdir -p .autopilot/commands .autopilot/gates
cat > todo.md <<'T'
# todo
## Plan
1. [ ] **#1 — Thing** (M)
   a. [ ] **Runnable** (S; sonnet): do it
   b. [ ] **Waiter** (S; sonnet; needs a): later
   c. [ ] **Gated** (S; needs user): deploy to Prod
   d. [~] **Reviewed** (S; sonnet): bad
   e. [x] **Done** (S)
## Questions
- one?
T
echo '[{"id":"#1 a","desc":"code-writer: x","since":1}]' > .autopilot/slots.json
touch .autopilot/commands/merge.md .autopilot/gates/g1.md .autopilot/STOP
printf 'l1\nl2\n' > .autopilot/log.md
echo '{"five_hour":{"utilization":0.25,"resetsAt":99999999999},"seven_day":{"utilization":0.5,"resetsAt":1}}' > .autopilot/usage.json
printf '{"ts":"%sT01:00:00Z","id":"#0 z","result":"ok","score":7}\n{"ts":"2000-01-01T00:00:00Z","id":"#0 old","result":"ok","score":1}\n' "$(date -u +%F)" > .autopilot/outcomes.jsonl
O=$(bash "$S"); echo "$O" | jq -e . >/dev/null
echo "$O" | jq -e '
 (.done|map(select(.id=="#1 e" and .name=="Done"))|length)==1
 and (.done|map(select(.name=="Runnable"))|length)==0
 and (.done|map(select(.id=="#0 z" and .result=="ok" and .score==7))|length)==1
 and (.done|map(select(.id=="#0 old"))|length)==0
 and (.base|test("^[0-9a-f]{12}$"))' >/dev/null
echo "$O" | jq -e '
 (keys|sort)==(["slots","running","done","base","tick","queue","blocked","review","gates","questions","releases","stop","usage","log","picked"]|sort)
 and .slots==4 and .running[0].id=="#1 a" and has("tick")
 and .queue==[{"id":"#1 a","name":"Runnable","meta":"S; sonnet"}]
 and (.blocked|map([.id,.why])==[["#1 b","waits on a"],["#1 c","gated (needs approval)"],["#1 d","failed review"]])
 and .gates==1 and .questions==1 and .releases==["merge"] and .stop==true
 and .usage=={"five":{"pct":25,"cap":80},"week":{"pct":0,"cap":85}} and .log==["l1","l2"]' >/dev/null
# empty dir must not error
E=$(mktemp -d); (cd "$E"; bash "$S" | jq -e '.queue==[] and .running==[] and .stop==false' >/dev/null); rm -rf "$E"
# picked: read when a tick is alive (pgrep stubbed), [] otherwise; picked ids leave .queue; (approved ...) stripped from names
mkdir -p bin; printf '#!/bin/sh\necho 123\n' > bin/pgrep; chmod +x bin/pgrep
printf '[{"id":"#1 a","name":"Runnable","since":5}]\n' > .autopilot/picked.json
PATH="$D/bin:$PATH" bash "$S" | jq -e '.picked==[{"id":"#1 a","name":"Runnable","since":5}] and (.queue|map(.id)|index("#1 a")|not)' >/dev/null
mkdir -p nobin; printf '#!/bin/sh\nexit 1\n' > nobin/pgrep; chmod +x nobin/pgrep
PATH="$D/nobin:$PATH" bash "$S" | jq -e '.picked==[]' >/dev/null
rm .autopilot/picked.json; PATH="$D/bin:$PATH" bash "$S" | jq -e '.picked==[] and (.queue|map(.id)|index("#1 a"))' >/dev/null
sed -i 's/\*\*Runnable\*\* (S; sonnet)/**Runnable** (approved 2026-11-19) (S; sonnet)/' todo.md
bash "$S" | jq -e '[.queue[]|select(.id=="#1 a")|.name]==["Runnable"]' >/dev/null
# new-format fixture + precondition gate + #24 blocked reasons
F=$(mktemp -d); (cd "$F"; mkdir -p .autopilot
cat > todo.md <<'T'
## #11577 Pack
- [x] **a. Done one** (M; done 2026-11-19)
- [ ] **b5. Runnable** (S; sonnet)
- [ ] **c. Waiter** (S; sonnet; needs b5, d)
- [ ] **d. Gated** (S; needs user)
- [ ] **e. Topup** (M; sonnet; approved 2026-11-19: Daniel tops up OpenRouter, check limit_remaining first, stop if lower)
- [ ] **f. Met** (M; sonnet; approved 2026-11-19: Daniel tops up OpenRouter, check limit_remaining first, stop if lower; precondition met 2026-11-30)
- [ ] **g. Free** (S; sonnet; needs a top-up)
- [ ] **h. Plain** (S; sonnet; approved 2026-11-19; OpenRouter)
   - **(note) 1c. x**
## #2 Rules
- [ ] **a. Dated** (S; sonnet) run on or after 2026-12-01
- [ ] **b. Inl** (S; inline)
- [ ] **c. Hum** (S; sonnet; approved 2026-11-19) human step: owner posts
- [ ] **d. Plain** (S; sonnet)
T
STATE_TODAY=2026-11-30 bash "$S" | jq -e '
 (.done|map(.id)|index("#11577 a")!=null)
 and ([.queue[]|select(.id|startswith("#11577"))|.id]==["#11577 b5","#11577 f","#11577 h"])
 and ([.blocked[]|select(.id|startswith("#11577"))|{(.id):.why}]|add|
   .["#11577 c"]=="waits on b5" and .["#11577 d"]=="gated (needs approval)"
   and (.["#11577 e"]|startswith("gated (precondition:")) and (.["#11577 g"]|startswith("gated (precondition:")))
 and ([.blocked[]|select(.id=="#2 a")|.why]==["not before 2026-12-01"])
 and ([.blocked[]|select(.id=="#2 b")|.why]==["inline (run /next)"])
 and ([.blocked[]|select(.id=="#2 c")|.why]==["gated (human)"])
 and ([.queue[]|select(.id=="#2 d")]|length==1)' >/dev/null
STATE_TODAY=2026-12-02 bash "$S" | jq -e '[.queue[]|select(.id=="#2 a")]|length==1' >/dev/null
printf '000003a. [ ] **#174 — X** (M)\n   a. [ ] **S** (S; sonnet)\n' > todo.md
bash "$S" | jq -e '[.queue[].id]==["#174 a"]' >/dev/null ) || { echo FAIL new-format; exit 1; }
rm -rf "$F"
echo PASS
