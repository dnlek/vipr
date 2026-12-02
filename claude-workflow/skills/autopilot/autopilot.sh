#!/usr/bin/env bash
set -u
ORIG_ARGS=("$@")   # kept for self-reload (loop() clobbers $@)
usage() { cat <<'EOF'
Usage: autopilot [hub|loop|init|status|tasks|state|ui|migrate|chat] [options] [project-dir]   (dir defaults to CWD)

  init                  create .autopilot/ with defaults
  status                print open steps, gates, usage
  tasks [--watch]       pipeline view: slots, queue, blocked, gates (no LLM, instant); --watch redraws every 2s
  state                 print raw pipeline state JSON
  ui [--port N]         serve the live pipeline view over http (prints URL with key; default port 8787)
  migrate [--create [--yes]|--rewrite [--apply]]  dry run: map todo.md #ids to issues, flag collisions; --create makes one issue per open item (label todo) + idmap; --rewrite renumbers ids in todo.md/.autopilot (dry unless --apply)
  hub (default)         always-on remote-control session + background tick loop: events stream into it, type there (phone ok) to /todo, /design, /approve; exit it to stop [HUB_MODEL=sonnet] [HUB_COMPACT_PCT=30]
  chat                  open a session any time (remote-control, phone-reachable): /todo to add work, /design to design
  loop                  plain tick loop, no session. Stop: touch .autopilot/STOP
                        Run one tick past a usage cap: touch .autopilot/FORCE (or /tick force)

Options (each overrides the env var in brackets):
  --branch current|daily  current: work on the checked-out branch, main included (default); daily: switch to autopilot/<date> [BRANCH]
  --on-idle quit|repl|ask|wait  when nothing to do: quit; repl opens /approve if gates wait, then exits; ask (default) opens /approve in a remote-control session (phone-reachable), then resumes ticking after you exit it; wait polls again [ON_IDLE]
  --once                  single tick [ONCE=1]
  --rc[=NAME]             start interactive sessions (hub, chat, ask/repl) with remote control, phone-reachable; NAME defaults to autopilot-<dir> [RC=1|NAME]
  --continue              resume the last claude session in this folder in those sessions [CONT=1]
  --five-cap PCT          pause until reset at this % of the 5h window (default 80) [FIVE_CAP]
  --week-cap PCT          same for the weekly window (default 85) [WEEK_CAP]
  --idle-sleep SEC        poll interval with --on-idle wait (default 3600) [IDLE_SLEEP]
  --limit-sleep SEC       sleep after a usage-limit error (default 1800) [LIMIT_SLEEP]
  --model NAME            tick model (default haiku) [MODEL]
  --budget USD            per-tick budget (default 1.5) [TICK_BUDGET]
  -h, --help              this text
EOF
}
sub=""; dir=.
while [ $# -gt 0 ]; do
  case $1 in
    -h|--help) usage; exit 0;;
    init|status|tasks|state|ui|migrate|chat|hub) sub=$1;;
    loop) PLAIN=1;;
    --watch) WATCH=1;;
    --port) [ $# -ge 2 ] || { echo "--port needs a value" >&2; exit 2; }; UIPORT=$2; shift;;
    --once) ONCE=1;;
    --create|--yes|--rewrite|--apply) MIG="${MIG:-} $1";;
    --rc) RC=1;;
    --rc=*) RC=${1#--rc=}; [ -n "$RC" ] || RC=1;;
    --continue) CONT=1;;
    --branch|--on-idle|--five-cap|--week-cap|--idle-sleep|--limit-sleep|--model|--budget)
      [ $# -ge 2 ] || { echo "$1 needs a value" >&2; exit 2; }
      case $1 in --branch) BRANCH=$2;; --on-idle) ON_IDLE=$2;; --five-cap) FIVE_CAP=$2;; --week-cap) WEEK_CAP=$2;;
        --idle-sleep) IDLE_SLEEP=$2;; --limit-sleep) LIMIT_SLEEP=$2;; --model) MODEL=$2;; --budget) TICK_BUDGET=$2;; esac
      shift;;
    -*) echo "unknown option $1" >&2; usage >&2; exit 2;;
    *) dir=$1;;
  esac
  shift
done
cd "$dir" || exit 1
[ -z "$sub" ] && [ -z "${PLAIN:-}" ] && sub=hub
if [ -t 1 ]; then B=$'\e[1m'; D=$'\e[2m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; C=$'\e[36m'; Z=$'\e[0m'; else B= D= G= Y= R= C= Z=; fi
say() { printf '%s%s%s %s\n' "$D" "$(date +%H:%M:%S)" "$Z" "$*"; }   # timestamped line
rule() { printf '%s── %s ─────────────────────────────%s\n' "$D" "$*" "$Z"; }
RC_NAME="autopilot-$(basename "$PWD")"; [ "${RC:-1}" = 1 ] || RC_NAME=$RC   # RC=1 → default name, else RC is the name
cl() { claude ${RC:+--remote-control "$RC_NAME"} ${CONT:+--continue} "$@"; }   # interactive claude; --rc / --continue opt-in
# session [prompt]: interactive remote-control claude; exits itself once a skill touches .autopilot/session.done
session() {
  rm -f .autopilot/session.done
  ( while [ ! -e .autopilot/session.done ]; do sleep 2; done; sleep 4; pkill -TERM -P $$ -f '(^|/)claude( |$)' ) & local w=$!
  cl "$@" </dev/tty
  kill $w 2>/dev/null; rm -f .autopilot/session.done
}
[ "$sub" = chat ] && { mkdir -p .autopilot; say "chat ${RC:+on remote control (${RC_NAME})}: /todo <request> to add work, /design to design"; session; exit 0; }
ev() { [ -n "${HUB:-}" ] && printf '%s %s\n' "$(date +%H:%M)" "$*" >> .autopilot/events.log; }
# tools [extra...]: --allowedTools value = allow.base + .autopilot/allow.txt (user-approved via /approve) + extras
tools() { { cat "$(dirname "$(readlink -f "$0")")/allow.base"; cat .autopilot/allow.txt 2>/dev/null; printf '%s\n' "$@"; } | grep -v '^$' | paste -sd' ' -; }
PW="mcp__plugin_playwright_playwright__browser_navigate mcp__plugin_playwright_playwright__browser_snapshot mcp__plugin_playwright_playwright__browser_click mcp__plugin_playwright_playwright__browser_evaluate mcp__plugin_playwright_playwright__browser_emulate_media mcp__plugin_playwright_playwright__browser_wait_for mcp__plugin_playwright_playwright__browser_hover mcp__plugin_playwright_playwright__browser_resize mcp__plugin_playwright_playwright__browser_take_screenshot mcp__plugin_playwright_playwright__browser_console_messages mcp__plugin_playwright_playwright__browser_network_requests"
# why_idle RAW OUT PICKED: one-line reason a tick ran nothing -> .autopilot/why-idle + one ev per distinct text (lastwhy)
why_idle() {
  local c b t d ask ev_ kind=permission stuck= nodeny
  # repeat picks: same step picked on consecutive non-WORKED ticks = stuck at 2. shortcut: progress = a WORKED line only (commits not checked); upgrade if ticks commit without WORKED
  if [ -n "${pk:-}" ] && [ "$pk" != none ]; then
    if [ "$pk" = "${lastpk:-}" ]; then pkn=$(( ${pkn:-0} + 1 )); else lastpk=$pk; pkn=1; fi
    [ "$pkn" -ge 2 ] && stuck=1
  else lastpk=; pkn=0; fi
  local sid=${pk%%,*} g; g=.autopilot/gates/$(printf '%s' "${sid#\#}" | tr ' ' -).md
  c=$(grep -ohiE 'denied: *[A-Za-z0-9_./-]+' "$1" 2>/dev/null | head -1 | sed 's/^[^:]*: *//')
  nodeny=
  if [ -n "$c" ]; then  # only real commands count: "denied: starved" is prose, not a denial
    case "$c" in uv|npm|npx|git|gh|pytest|python3|bash|curl|wrangler|claude) ;; *) command -v "$c" >/dev/null 2>&1 || { c=; nodeny=1; };; esac
  fi
  if [ -z "$c" ] && [ -z "$nodeny" ]; then  # wider net: every backticked token on every denied / permission / approval-required line, kept only if command-like (perms.sh --text); page paths and prose never count
    d=$( { cat "$1" 2>/dev/null; printf '\n%s\n' "$2"; } | grep -iE 'denied|permission (denied|required)|approval required')
    if [ -n "$d" ]; then
      c=$(printf '%s\n' "$d" | bash "${AP_DIR:-$(dirname "$(readlink -f "$0")")}/perms.sh" --text | head -1 | sed 's/^Bash(//; s/ \*)$//')
      [ -n "$c" ] || { c="step ${sid#\#}"; kind='needs user'; }
    fi
  fi
  b=$(printf '%s' "$2" | grep -m1 'Blocked:' | sed 's/.*Blocked: *//')
  if [ -n "$c" ] || { [ -n "$stuck" ] && [ -z "$b" ]; }; then
    if [ -n "$c" ]; then t="permission denied: $c → add Bash($c *) to .claude/settings.json"; [ "$kind" = permission ] || t="permission denied: $c"
    else kind='needs user'; c="step ${sid#\#}"; t="made no progress"; fi
    [ -n "$stuck" ] && t="$sid stuck: $t"
    # permission gate: one packet per step, no new one while it exists. shortcut: denial blamed on the first picked step; upgrade when ticks carry the denying step id
    # never for a step already [x] in todo.md
    if [ -n "${pk:-}" ] && [ "$pk" != none ] && [ ! -e "$g" ] && ! grep -qE "\[x\].*${sid// / ?}([^A-Za-z0-9]|$)" todo.md 2>/dev/null; then
      mkdir -p .autopilot/gates
      ev_="denied \`$c\` while running step $sid"
      ask="Step $sid was denied \`$c\`: allow it, rewrite the step, or skip?"
      [ "$kind" = 'needs user' ] && [ -n "$b" ] && [ -z "$stuck" ] && { ask="Step $sid was blocked: $(printf '%s' "$b" | cut -c1-120): rewrite or skip?"; ev_="blocked while running step $sid"; }  # no command in the denial text: ask about the Blocked line, never guess a command
      printf -- '---\nkind: %s\nstep: %s\nask: %s\nevidence: %s\nrecommend: allow\napprove-token: approved %s\n---\n' \
        "$kind" "$sid" "$ask" "$ev_" "$(date +%F)" > "$g"
    fi
  elif [ -n "$b" ]; then t="blocked: $b"
  elif [ "$3" = none ]; then t="nothing runnable: $(ls .autopilot/gates/*.md 2>/dev/null | wc -l) gated, $(cat .autopilot/gates.later 2>/dev/null | wc -l) waiting"; reask "$(ls .autopilot/gates/*.md 2>/dev/null | wc -l)"
  else return 0; fi
  printf '%s %s\n' "$(date +%H:%M)" "$t" > .autopilot/why-idle
  [ "$t" != "${lastwhy:-}" ] && ev "idle: $t"
  lastwhy=$t
}
# reask N: nothing runnable with N>=1 gates -> forget laststarved/lastg so the next pass re-emits, at most every REASK_SEC (default 1800); skipped while a hub question is pending (.autopilot/asking fresher than REASK_SEC)
reask() {
  local R=${REASK_SEC:-1800} n=$(date +%s) f
  [ "${1:-0}" -ge 1 ] || return 0
  for f in .autopilot/asking .autopilot/reask.ts; do [ -e "$f" ] && [ $(( n - $(stat -c %Y "$f") )) -lt "$R" ] && return 0; done
  laststarved=; lastg=; touch .autopilot/reask.ts
}
# stop_real: a real stop = STOP file, or the checked-out branch is neither autopilot/* nor the one recorded in .autopilot/branch
stop_real() {
  [ -e .autopilot/STOP ] && return 0
  local cb; cb=$(git branch --show-current 2>/dev/null)
  case "$cb" in "${PREFIX:-autopilot/}"*) return 1;; esac
  [ "$cb" != "$(cat .autopilot/branch 2>/dev/null)" ]
}
clear_slots() { [ -d .autopilot ] && printf '[]\n' > .autopilot/slots.json; rm -f .autopilot/picked.json; }
force_sleep() { local i=0; while [ $i -lt "$1" ] && [ ! -e .autopilot/FORCE ] && [ ! -e .autopilot/STOP ]; do sleep 5; i=$((i+5)); done; }
wake_sleep() { local i=0; while [ $i -lt "$1" ] && [ ! -e .autopilot/WAKE ] && [ ! -e .autopilot/STOP ]; do sleep 5; i=$((i+5)); done; rm -f .autopilot/WAKE; }
tasks() {
  local d; d=$(dirname "$(readlink -f "$0")")
  bash "$d/state.sh" | bash "$d/lanes.sh"
}
tasks_watch() {
  trap 'printf "\e[?25h"; exit 0' INT TERM; trap 'printf "\e[?25h"' EXIT
  printf '\e[?25l\e[2J'
  while :; do
    local out; out=$(tasks 2>&1)
    printf '\e[H%s\e[J' "$out"
    sleep 2
  done
}
[ "$sub" = state ] && { d=$(dirname "$(readlink -f "$0")"); exec bash "$d/state.sh"; }
[ "$sub" = ui ] && { exec python3 "$(dirname "$(readlink -f "$0")")/ui.py" --dir "$PWD" ${UIPORT:+--port "$UIPORT"}; }
[ "$sub" = tasks ] && { if [ -n "${WATCH:-}" ]; then tasks_watch; else tasks; fi; exit 0; }
[ "$sub" = migrate ] && exec "$(dirname "$(readlink -f "$0")")/../issues/migrate.sh" ${MIG:-}
[ -n "$sub" ] && [ "$sub" != hub ] && exec claude -p "/autopilot $sub" --model "${MODEL:-haiku}" --permission-mode acceptEdits --allowedTools "$(tools)"
mkdir -p .autopilot
# single loop: live pid in loop.pid (kill -0, as hubline.sh) that is not us -> refuse
op=$(cat .autopilot/loop.pid 2>/dev/null); [ -z "${AP_RELOAD:-}" ] && [ -n "$op" ] && [ "$op" != "$$" ] && kill -0 "$op" 2>/dev/null && { ev "loop already running (pid $op)"; exit 0; }
echo $$ > .autopilot/loop.pid
rm_pid() { [ "$(cat .autopilot/loop.pid 2>/dev/null)" = "$$" ] && rm -f .autopilot/loop.pid; return 0; }; trap rm_pid EXIT
# usage.json = latest rate_limit_event windows {five_hour,seven_day:{utilization,resetsAt}}; stale (reset passed) counts as 0
pct() { jq -r --arg k "$1" --argjson n "$(date +%s)" '(.[$k] // {}) | if (.resetsAt // 0) > $n then ((.utilization // 0)*1000|floor/10) else 0 end' .autopilot/usage.json 2>/dev/null || echo 0; }
reset_in() { jq -r --arg k "$1" --argjson n "$(date +%s)" '((.[$k].resetsAt // $n) - $n + 5)' .autopilot/usage.json 2>/dev/null || echo 3600; }
# reload_check: between ticks only. autopilot.sh changed on disk -> exec the fresh copy (syntax-checked first; a bad edit keeps the old code, one event)
reload_check() {
  local m; m=$(stat -c %Y "$me" 2>/dev/null) || return 0
  [ "$m" = "$m0" ] && return 0
  if bash -n "$me" 2>/dev/null; then
    ev "reload: autopilot.sh changed"
    AP_RELOAD=1 exec "$me" "${ORIG_ARGS[@]}"
  fi
  [ "$m" = "${mbad:-}" ] || { ev "reload skipped: syntax error"; mbad=$m; }
}
loop() { me=$(readlink -f "$0"); m0=$(stat -c %Y "$me"); mbad=
while [ ! -e .autopilot/STOP ]; do
  reload_check
  u5=$(pct five_hour); u7=$(pct seven_day)
  for w in "five_hour ${FIVE_CAP:-80} $u5" "seven_day ${WEEK_CAP:-85} $u7"; do
    set -- $w
    if awk "BEGIN{exit !($3 >= $2)}"; then
      if [ -e .autopilot/FORCE ]; then ev "force: running one tick past $1 cap"; continue; fi
      ev "paused: $1 usage $3% ≥ cap $2%, resumes in $(( $(reset_in $1) / 60 )) min"
      say "${Y}⏸ $1 usage $3% ≥ cap $2%${Z}; sleeping $(( $(reset_in $1) / 60 )) min until reset"
      [ -n "${ONCE:-}" ] && exit 0
      force_sleep "$(reset_in $1)"; continue 2
    fi
  done
  if [ "${BRANCH:-current}" = current ]; then  # work on the checked-out branch (main ok; detached HEAD refused)
    cur=$(git branch --show-current)
    [ -n "$cur" ] || { echo "refusing: detached HEAD"; exit 1; }
    echo "$cur" > .autopilot/branch
  else
    rm -f .autopilot/branch
    br="autopilot/$(date +%F)"  # branch made here, not in the tick: headless claude can't approve git checkout
    [ "$(git branch --show-current)" = "$br" ] || git switch "$br" 2>/dev/null || git switch -c "$br" || exit 1
  fi
  for k in merge deploy-preview deploy-prod; do  # user-approved release commands queued by /merge etc.; run before tick work, outside the tick (skills are user-invoked only)
    [ -e ".autopilot/commands/$k.md" ] || continue
    rule "release: $k"
    claude -p "/$k exec" --model "${MODEL:-haiku}" --max-budget-usd "${TICK_BUDGET:-1.5}" --permission-mode acceptEdits \
      --allowedTools "$(tools 'Bash(gh *)')" 2>&1 | tail -5
    ev "release: $k finished (see log.md)"; rm -f ".autopilot/commands/$k.md"
  done
  [ -n "${HUB:-}" ] && bash "$(dirname "$(readlink -f "$0")")/ready.sh" | while read -r l; do ev "$l"; done
  [ -s .autopilot/commands/edits.jsonl ] && ev "board: $(bash "$(dirname "$(readlink -f "$0")")/reorder.sh")"
  sd=$(dirname "$(readlink -f "$0")")
  # tidy todo.md before the tick; watchdog once per pass, deduped like lastg (empty line resets)
  tn=$(bash "$sd/tidy.sh" 2>/dev/null | awk '{print $1+0}'); [ "${tn:-0}" -gt 0 ] && ev "tidy: $tn changes"
  gs=$(bash "$sd/gitscan.sh" 2>/dev/null | head -1)
  [ -n "$gs" ] && [ "$gs" != "${lastgs:-}" ] && ev "$gs"; lastgs=$gs
  bash "$sd/ready.sh" drain  # queued deliver.sh runs, background (like the sense lane)
  # sense lane: one due sensor per pass, only with a free slot and 5h usage under the cap (static 0 = no LLM)
  sn=$(bash "$sd/due.sh" 2>/dev/null | head -1)
  if [ -n "$sn" ] && awk "BEGIN{exit !($u5 < ${FIVE_CAP:-80})}" \
     && [ "$(jq 'length' .autopilot/slots.json 2>/dev/null || echo 0)" -lt "$(bash "$sd/state.sh" 2>/dev/null | jq '.slots // 1')" ]; then
    r=$(bash "$sd/sense.sh" "$sn" 2>/dev/null | tail -1)
    case "$r" in
      "static 0") ev "sense: $sn clean" ;;
      static\ *|llm)
        claude -p "/autopilot sense $sn" --model "${MODEL:-haiku}" --max-budget-usd "${SENSE_BUDGET:-0.5}" \
          --permission-mode acceptEdits \
          --allowedTools "$(tools $PW)" 2>&1 | tail -3
        ev "sense: $sn → ${r#static } findings" ;;
    esac
  fi
  b5=$u5; b7=$u7
  raw=.autopilot/last-tick.jsonl
  rule "tick $(date +%H:%M)"
  bash "$sd/permgate.sh" 2>/dev/null | while read -r _ gid gl; do  # new permission packets -> hub runs /approve via its gates-waiting flow
    ev "permission needed: $gid $gl $(sed -n '/^rules:/,/^[a-z]*:/{s/^  - //p}' ".autopilot/gates/${gid#\#}-$gl.md" 2>/dev/null | paste -sd, -)"
  done
  pk=$(bash "$sd/state.sh" 2>/dev/null | bash "$sd/sched.sh" 2>/dev/null | paste -sd, -)  # picker chooses the steps (slots, usage cap, Files clashes)
  # picked.json: hub lanes until sub-agent events arrive (removed by clear_slots)
  bash "$sd/state.sh" 2>/dev/null | jq -c --arg pk "${pk:-none}" --argjson now "$(date +%s)" '[.queue[]|select(.id as $i|($pk|split(",")|index($i)))|{id,name,since:$now}]' > .autopilot/picked.json 2>/dev/null || echo '[]' > .autopilot/picked.json
  claude -p "/autopilot picked: ${pk:-none}" --model "${MODEL:-haiku}" \
    --max-budget-usd "${TICK_BUDGET:-1.5}" \
    --permission-mode acceptEdits \
    --allowedTools "$(tools)" \
    --output-format stream-json --verbose 2>&1 | tee "$raw" \
    | tee >(jq -nR --unbuffered -r -f "$(dirname "$(readlink -f "$0")")/slots.jq" | while IFS= read -r l; do printf '%s\n' "$l" > .autopilot/slots.json.tmp && mv .autopilot/slots.json.tmp .autopilot/slots.json; done) \
    | tee >(if [ -n "${HUB:-}" ]; then jq -nrR --unbuffered -f "$(dirname "$(readlink -f "$0")")/agents.jq" | while read -r l; do printf '%s\n' "$l"; done; else cat >/dev/null; fi) \
    | jq -rR --unbuffered -f "$(dirname "$(readlink -f "$0")")/progress.jq"
  rc=${PIPESTATUS[0]}
  rm -f .autopilot/FORCE
  sleep 0.3; clear_slots   # process substitutions may still be flushing
  out=$(jq -r 'select(.type=="result") | .result // empty' "$raw" 2>/dev/null)
  jq -c 'select(.type=="rate_limit_event") | .rate_limit_info.unifiedWindows' "$raw" 2>/dev/null | tail -1 > .autopilot/usage.new && [ -s .autopilot/usage.new ] && mv .autopilot/usage.new .autopilot/usage.json
  u5=$(pct five_hour); u7=$(pct seven_day)
  d5=$(awk "BEGIN{d=$u5-$b5; print (d<0 ? $u5 : d)}"); d7=$(awk "BEGIN{d=$u7-$b7; print (d<0 ? $u7 : d)}")  # window reset mid-tick -> whole new value
  jq -nc --arg ts "$(date -u +%FT%TZ)" --argjson a "$u5" --argjson b "$u7" --argjson d5 "$d5" --argjson d7 "$d7" --arg w "$(printf '%s' "$out" | tail -1)" '{ts:$ts,five_hour:$a,seven_day:$b,d5:$d5,d7:$d7,what:$w}' >> .autopilot/cost.jsonl
  # autopilot's own share of the current windows = sum of tick deltas since each window opened (resetsAt - 5h / - 7d)
  s5=$(jq -s --argjson t "$(jq '.five_hour.resetsAt-18000' .autopilot/usage.json)" '[.[]|select(((.ts|try fromdate catch 0)>$t))|.d5//0]|add//0|.*10|round/10' .autopilot/cost.jsonl 2>/dev/null)
  s7=$(jq -s --argjson t "$(jq '.seven_day.resetsAt-604800' .autopilot/usage.json)" '[.[]|select(((.ts|try fromdate catch 0)>$t))|.d7//0]|add//0|.*10|round/10' .autopilot/cost.jsonl 2>/dev/null)
  printf '%s  cost%s  tick 5h +%s%% wk +%s%%  %s│%s  autopilot 5h %s%% wk %s%%  %s│%s  total 5h %s%%/%s wk %s%%/%s\n' "$D" "$Z" "$d5" "$d7" "$D" "$Z" "${s5:-0}" "${s7:-0}" "$D" "$Z" "$u5" "${FIVE_CAP:-80}" "$u7" "${WEEK_CAP:-85}"
  printf '%s %s\n' "$(date -Is)" "$(printf '%s' "$out" | tail -1)" >> .autopilot/runner.log
  last=$(printf '%s' "$out" | tail -1); case "$last" in *WORKED*) col=$G;; *STOP*) col=$R;; *) col=$C;; esac; printf '%s  ▶ %s%s\n' "$col$B" "$last" "$Z"
  case "$last" in *STOP*|*fail*|*blocked*|*review*) ev "tick: ${last#AUTOPILOT: } (5h ${u5}% wk ${u7}%)";; esac  # routine ticks stay out of the hub (a wake = a model turn)
  [ -n "${HUB:-}" ] && bash "$(dirname "$(readlink -f "$0")")/ready.sh" | while read -r l; do ev "$l"; done
  if [ -n "${HUB:-}" ] && [ -f "$sd/starved.sh" ]; then  # starved steps (<id>|<name>|<kind>|<unlocks N>); one event per distinct set, skip gates.later
    touch .autopilot/gates.later  # must exist: an empty first awk file with NR==FNR would swallow stdin
    sl=$(bash "$sd/state.sh" 2>/dev/null | bash "$sd/starved.sh" 2>/dev/null | awk -F'|' -v c="$(date -d "-${LATER_SEC:-86400} sec" +%F)" 'FILENAME==ARGV[1]{k=$0;if(match(k,/ [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$/)){d=substr(k,RSTART+1);k=substr(k,1,RSTART-1);if(d<=c)next}l[k]=1;next} !($1 in l)' .autopilot/gates.later -)
    st=$(printf '%s\n' "$sl" | awk -F'|' 'NF{printf "%s%s %s [%s]", (c++?"; ":""), $1,$2,$3}')
    ids=$(printf '%s\n' "$sl" | awk -F'|' 'NF{print $1}' | sort -u)
    # emit when an id not yet in starved.seen appears, or laststarved was cleared (reask); an id leaves seen when it leaves the set
    new=$(printf '%s\n' "$ids" | grep -vxFf .autopilot/starved.seen - 2>/dev/null | grep -c .)
    if [ -n "$st" ] && { [ "${new:-0}" -gt 0 ] || [ -z "${laststarved:-}" ]; }; then ev "starved ($(printf '%s' "$st" | awk -F'; ' '{print NF}')): $st"; fi
    printf '%s\n' "$ids" | grep . > .autopilot/starved.seen; laststarved=$st
  fi
  if printf '%s' "$out" | grep -qiE 'usage limit|rate limit|limit reached|overloaded'; then sleep "${LIMIT_SLEEP:-1800}"
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: STOP' && stop_real; then ev "STOP: autopilot stopped"; break
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: STOP'; then  # shortcut: a STOP with no STOP file and a valid branch is a blocked step, not a stop; upgrade when the tick stops emitting STOP for blocks
    w0=${lastwhy:-}; why_idle "$raw" "$out" "${pk:-none}"
    [ "${lastwhy:-}" = "$w0" ] && [ -z "${laststop:-}" ] && { ev "idle: tick said STOP but no STOP file; treated as blocked"; laststop=1; }  # why_idle's own idle: event counts as the one
    sleep "${IDLE_SLEEP:-60}"
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: WORKED'; then lastpk=; pkn=0; laststop=; sleep 5
  else  # IDLE: quit (default) | repl (open /approve if gates are waiting, else quit) | wait (sleep IDLE_SLEEP, poll again)
    why_idle "$raw" "$out" "${pk:-none}"
    case "${ON_IDLE:-ask}" in
      wait) if [ -n "${HUB:-}" ]; then  # tell the hub once per distinct gate set, then sleep until WAKE or IDLE_SLEEP
              g=$(grep -H '^kind:' .autopilot/gates/*.md 2>/dev/null | sed 's#.*/##' | awk -F: 'NR==FNR{sub(/ .*/,"");sub(/\.md$/,"");l[$0]=1;next} {n=$1;sub(/\.md$/,"",n)} !(n in l)' "$( [ -f .autopilot/gates.later ] && echo .autopilot/gates.later || echo /dev/null )" -)
              [ -n "$g" ] && [ "$g" != "${lastg:-}" ] && ev "gates waiting ($(printf '%s\n' "$g" | wc -l)): $(printf '%s' "$g" | tr '\n' ';') -> /approve now for non-design, ask /design (Design now / Later) for kind design"
              lastg=$g; wake_sleep "${IDLE_SLEEP:-900}"
            else sleep "${IDLE_SLEEP:-3600}"; fi ;;
      ask) if grep -qs '^kind: *design' .autopilot/gates/*.md 2>/dev/null; then say "${Y}● design needed${Z}: opening /design ${RC:+on remote control (${RC_NAME})}; exits when done, then ticks resume"; session "/design"
           elif ls .autopilot/gates/*.md >/dev/null 2>&1; then say "${Y}● blocked${Z}: opening /approve ${RC:+on remote control (${RC_NAME})}; exits when all gates are decided, then ticks resume"; session "/approve"
           else say "${G}✓ idle${Z}: nothing to do"; break; fi
           ls .autopilot/gates/*.md >/dev/null 2>&1 && { echo "gates still open; stopping"; break; } ;;
      repl) say idle; ls .autopilot/gates/*.md >/dev/null 2>&1 && exec claude ${RC:+--remote-control "$RC_NAME"} ${CONT:+--continue} "/approve"; break ;;
      *)    say "idle: nothing to do (--on-idle ask|wait|repl)"; break ;;
    esac
  fi
  [ -n "${ONCE:-}" ] && break
  [ $rc -ne 0 ] && sleep 60
done; }
if [ "$sub" = hub ]; then
  export HUB=1 ON_IDLE=wait; [ -n "${AP_RELOAD:-}" ] && { loop; exit 0; }   # reloaded loop: no second hub
  : > .autopilot/events.log; rm -f .autopilot/WAKE .autopilot/STOP
  loop >> .autopilot/live.log 2>&1 & lp=$!
  python3 "$(dirname "$(readlink -f "$0")")/ui.py" --dir "$PWD" ${UIPORT:+--port "$UIPORT"} > .autopilot/ui.out 2>&1 & up=$!
  trap 'kill $lp $up 2>/dev/null; pkill -P $lp 2>/dev/null; clear_slots; rm_pid' EXIT
  for _ in 1 2 3 4 5 6 7 8 9 10; do url=$(head -1 .autopilot/ui.out 2>/dev/null); [ -n "$url" ] && break; sleep 0.5; done
  [ -n "${url:-}" ] && { printf '%s\n' "$url" > .autopilot/ui.url; say "hub: pipeline view $url"; ev "hub: pipeline view $url"; }
  say "hub: ticks run in background (tail -f .autopilot/live.log); events appear in the session ($RC_NAME)"
  hub_rules="You are the autopilot hub for this project: a chat front-end to a background tick loop. Events arrive from .autopilot/events.log (Monitor). Routine progress (picks, agents, ticks) lives in the statusline and board: events are only exceptions, so don't narrate progress. Event: reply with ONE short line, no tool calls; 'gates waiting' → run /approve at once for non-design packets; for kind: design ones ask ONE question (Design now / Later) and on Later append the packet name to .autopilot/gates.later; packets listed in .autopilot/gates.later → stay silent; 'dirty: ...' → show it in one line and offer /deliver; 'idle: <reason>' → state the reason in one line, then act: if non-design .autopilot/gates/*.md packets not listed in .autopilot/gates.later exist → run the /approve flow now (skill claude-workflow/skills/approve/SKILL.md steps 2-5: one AskUserQuestion, up to 4 questions, the packet ask as the question, options per kind; permission packets use Allow for autopilot / Allow always / Rewrite step / Skip); else if the idle reason names a needs-user or failed-review step → run the /unblock flow for that step; then touch .autopilot/WAKE. Around every AskUserQuestion for a gates/starved event: touch .autopilot/asking before asking and rm -f it after (the loop does not re-ask while it is fresh). Never tell the user to run /approve, /unblock or /design: run the flow and show the question with its answers; 'starved (n): ...' → run /approve starved flow: ONE AskUserQuestion, up to 4 candidates, one question each: 'I am going to work on <id> <name> (<why blocked>): ', options Accept (Recommended) / Skip / Other…; Accept → gated: append 'approved <date>' to the step in todo.md, failed-review/needs-user: run the /unblock flow for that step; Skip → mark '[~] skipped <date>'; Other → edit the step per the user text; ids in .autopilot/gates.later → no question; always finish by touch .autopilot/WAKE. Messages from the user: (1) QUESTION (status, why, how, what's next, code) → answer directly, read-only (todo.md, .autopilot/, git log, grep/Read); be brief. (2) REQUEST TO DO SOMETHING → never do the work yourself and never edit source: run the /todo skill to plan it into todo.md (ungated unless it truly needs the user), then touch .autopilot/WAKE so the next tick runs it, and reply with the item id + 'queued'. When later events show its tick/agents finishing, say so in one line with the id. Design or open-ended asks → /design. (3) RELEASE words: 'merge' → /merge, 'deploy preview' → /deploy-preview, 'deploy prod/production' → /deploy-prod. Run them only on the user's explicit say-so, never chain or suggest-and-run; each confirms itself, then queues the act for the next tick (autopilot runs it in the background; 'now' runs it inline). Relay the 'release:' event when it lands. 'ready to test' event → run the step's Test: command(s) yourself with Bash (they live in claude-workflow/skills/autopilot/test/*.test.sh), then reply in one line: passed or failed (with the failing check). Passed → ask the ship question below for that id directly. Failed → tell the user the failing check in 2 lines, then ONE AskUserQuestion: Found a problem / Later. Only for checks a machine cannot do (live terminal or UI look) → tell the user what to check in 2 lines, then ONE AskUserQuestion: Tests pass, continue / Found a problem / Later; Tests pass → ask the ship question below for that id; Found a problem → run /todo to plan the fix; Later → append the id to .autopilot/ready.later and stay silent. 'ready to ship' event (autopilot's own tests passed) or Tests pass → ONE AskUserQuestion (multiSelect): Commit + push / Merge / Deploy preview / Not now; run the skill for each selected answer in that order, one at a time, relaying each result (/deliver for commit and push, /merge, /deploy-preview); a kind: commit packet is NEVER put in that multiSelect: ask it through the approve flow (SKILL.md kind: commit) with options Approve (Recommended) / Edit / Do not commit; Approve commits only, never pushes; Not now → append the id to .autopilot/ready.later and stay silent about it; ids in .autopilot/ready.later → no question. Deploy prod is NEVER offered in that list: only run /deploy-prod when the user types deploy prod. (4) If unsure which, ask one short question. Ticks are separate headless processes: never spawn agents for tick work. Keep context small: never Read whole files or dump logs; grep/tail narrow; no recaps."
  CLAUDE_AUTOCOMPACT_PCT_OVERRIDE="${HUB_COMPACT_PCT:-30}" cl --model "${HUB_MODEL:-sonnet}" --settings "{\"statusLine\":{\"type\":\"command\",\"command\":\"bash $(dirname "$(readlink -f "$0")")/hubline.sh\",\"refreshInterval\":2}}" --append-system-prompt "$hub_rules" "Load the Monitor tool (ToolSearch select:Monitor) and arm it on: tail -n0 -F .autopilot/events.log (timeout_ms 1800000; re-arm whenever it expires). Then say 'hub ready' with the open-step count (grep -c '\\[ \\]' todo.md)." </dev/tty
  exit 0
fi
trap 'clear_slots; rm_pid' EXIT
loop
