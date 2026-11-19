#!/usr/bin/env bash
set -u
usage() { cat <<'EOF'
Usage: autopilot [init|status|tasks|chat|hub] [options] [project-dir]   (dir defaults to CWD)

  init                  create .autopilot/ with defaults
  status                print open steps, gates, usage
  tasks                 list what is running, queued next, and blocked (no LLM, instant)
  hub                   always-on remote-control session + background tick loop: events stream into it, type there (phone ok) to /todo, /design, /approve; exit it to stop [HUB_MODEL=sonnet]
  chat                  open a session any time (remote-control, phone-reachable): /todo to add work, /design to design
  (none)                run the tick loop. Stop: touch .autopilot/STOP

Options (each overrides the env var in brackets):
  --branch daily|current  daily: autopilot/<date> (default); current: stay on checked-out branch, never main/master [BRANCH]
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
    init|status|tasks|chat|hub) sub=$1;;
    --once) ONCE=1;;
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
wake_sleep() { local i=0; while [ $i -lt "$1" ] && [ ! -e .autopilot/WAKE ] && [ ! -e .autopilot/STOP ]; do sleep 5; i=$((i+5)); done; rm -f .autopilot/WAKE; }
tasks() {
  local P=$'\e[0m'; printf '%srunning%s\n' "$B" "$Z"
  local pids; pids=$(pgrep -f '[c]laude.* -p /(autopilot|merge|deploy)' | tr '\n' ' ')
  [ -n "$pids" ] && { printf '  tick running (pid %s)\n' "${pids% }"; tail -1 .autopilot/live.log 2>/dev/null | cut -c1-120 | sed 's/^/    /'; } || echo "  idle"
  for f in .autopilot/commands/*.md; do [ -e "$f" ] && printf '  queued release: %s\n' "$(basename "$f" .md)"; done
  [ -e .autopilot/STOP ] && echo "  STOP file present"
  [ -f todo.md ] || { echo "no todo.md"; return; }
  awk -v B="$B" -v Z="$Z" '
    function flush(  i,n,k,w,j,m,gated,why) {
      for (i=1;i<=ns;i++) {
        if (st[i]=="x"||st[i]=="-") continue
        why=""
        if (st[i]=="~") why="failed review"
        else {
          n=split(nd[i],w,/[^a-z]+/)
          for (j=1;j<=n;j++) if (w[j]!="" && length(w[j])==1 && (w[j] in done)==0 && w[j]!=let[i] && (w[j] in have)) why="waits on " w[j]
          if (why=="" && tx[i] ~ /needs user|[Aa]pproves|spends|OpenRouter|[Pp]rod|R2|[Dd]eploy|never_auto/ && tx[i] !~ /approved 20/) why="gated (needs approval)"
        }
        line=sprintf("  %s %s %s", id, let[i], nm[i])
        if (why=="") { nextn++; nextl[nextn]=line " [" md[i] "]" } else { bl++; bll[bl]=line "  — " why }
      }
      ns=0; delete done; delete have
    }
    /^(## |[0-9]+\. )/ && /#[0-9]+/ { flush(); match($0,/#[0-9]+/); id=substr($0,RSTART,RLENGTH); next }
    match($0,/^[ \t]*[a-z]\. \[.\] /) {
      ns++; l=substr($0,RSTART,RLENGTH); sub(/^[ \t]*/,"",l); let[ns]=substr(l,1,1); st[ns]=substr(l,5,1)
      t=substr($0,RLENGTH+1); tx[ns]=t; nm[ns]=t; sub(/^\*\*/,"",nm[ns]); sub(/\*\*.*/,"",nm[ns])
      md[ns]="?"; if (match(t,/\([^)]*\)/)) { m=substr(t,RSTART+1,RLENGTH-2); md[ns]=m; if (match(m,/needs [^;)]*/)) nd[ns]=substr(m,RSTART+6,RLENGTH-6); sub(/;? *needs.*/,"",md[ns]) }
      have[let[ns]]=1; if (st[ns]=="x") done[let[ns]]=1
    }
    END { flush()
      printf "%snext%s\n", B, Z; for (i=1;i<=nextn;i++) print nextl[i]; if (!nextn) print "  none"
      printf "%sblocked%s\n", B, Z; for (i=1;i<=bl;i++) print bll[i]; if (!bl) print "  none" }
  ' todo.md
  local g q; g=$(ls .autopilot/gates/*.md 2>/dev/null | wc -l); q=$(awk '/^## Questions/{f=1;next}/^## /{f=0}f&&/[^ ]/' todo.md | wc -l)
  echo "  gate packets: $g (/approve) · open questions: $q (/unblock)"
}
[ "$sub" = tasks ] && { tasks; exit 0; }
[ -n "$sub" ] && [ "$sub" != hub ] && exec claude -p "/autopilot $sub" --model "${MODEL:-haiku}" --permission-mode acceptEdits --allowedTools "Bash(git *) Bash(ls *) Bash(grep *)"
mkdir -p .autopilot
# usage.json = latest rate_limit_event windows {five_hour,seven_day:{utilization,resetsAt}}; stale (reset passed) counts as 0
pct() { jq -r --arg k "$1" --argjson n "$(date +%s)" '(.[$k] // {}) | if (.resetsAt // 0) > $n then ((.utilization // 0)*1000|floor/10) else 0 end' .autopilot/usage.json 2>/dev/null || echo 0; }
reset_in() { jq -r --arg k "$1" --argjson n "$(date +%s)" '((.[$k].resetsAt // $n) - $n + 5)' .autopilot/usage.json 2>/dev/null || echo 3600; }
loop() { while [ ! -e .autopilot/STOP ]; do
  u5=$(pct five_hour); u7=$(pct seven_day)
  for w in "five_hour ${FIVE_CAP:-80} $u5" "seven_day ${WEEK_CAP:-85} $u7"; do
    set -- $w
    if awk "BEGIN{exit !($3 >= $2)}"; then
      ev "paused: $1 usage $3% ≥ cap $2%, resumes in $(( $(reset_in $1) / 60 )) min"
      say "${Y}⏸ $1 usage $3% ≥ cap $2%${Z}; sleeping $(( $(reset_in $1) / 60 )) min until reset"
      [ -n "${ONCE:-}" ] && exit 0
      sleep "$(reset_in $1)"; continue 2
    fi
  done
  if [ "${BRANCH:-daily}" = current ]; then  # stay on the current branch (never main/master)
    cur=$(git branch --show-current)
    case "$cur" in main|master|"") echo "refusing: BRANCH=current on '$cur'"; exit 1;; esac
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
      --allowedTools "Bash(npm *) Bash(npx *) Bash(git *) Bash(gh *) Bash(grep *) Bash(ls *) Bash(curl *) Bash(wrangler *)" 2>&1 | tail -5
    ev "release: $k finished (see log.md)"; rm -f ".autopilot/commands/$k.md"
  done
  b5=$u5; b7=$u7
  raw=.autopilot/last-tick.jsonl
  rule "tick $(date +%H:%M)"
  claude -p "/autopilot" --model "${MODEL:-haiku}" \
    --max-budget-usd "${TICK_BUDGET:-1.5}" \
    --permission-mode acceptEdits \
    --allowedTools "Bash(npm *) Bash(npx *) Bash(git *) Bash(grep *) Bash(ls *) Bash(curl *) Bash(wrangler *)" \
    --output-format stream-json --verbose 2>&1 | tee "$raw" \
    | tee >(if [ -n "${HUB:-}" ]; then jq -nrR --unbuffered -f "$(dirname "$(readlink -f "$0")")/agents.jq" | while read -r l; do ev "$l"; done; else cat >/dev/null; fi) \
    | jq -rR --unbuffered -f "$(dirname "$(readlink -f "$0")")/progress.jq"
  rc=${PIPESTATUS[0]}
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
  case "$last" in *IDLE*) ;; *) ev "tick: ${last#AUTOPILOT: } (5h ${u5}% wk ${u7}%)";; esac
  if printf '%s' "$out" | grep -qiE 'usage limit|rate limit|limit reached|overloaded'; then sleep "${LIMIT_SLEEP:-1800}"
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: STOP'; then ev "STOP: autopilot stopped"; break
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: WORKED'; then sleep 5
  else  # IDLE: quit (default) | repl (open /approve if gates are waiting, else quit) | wait (sleep IDLE_SLEEP, poll again)
    case "${ON_IDLE:-ask}" in
      wait) if [ -n "${HUB:-}" ]; then  # tell the hub once per distinct gate set, then sleep until WAKE or IDLE_SLEEP
              g=$(grep -H '^kind:' .autopilot/gates/*.md 2>/dev/null | sed 's#.*/##')
              [ -n "$g" ] && [ "$g" != "${lastg:-}" ] && ev "gates waiting ($(printf '%s\n' "$g" | wc -l)): $(printf '%s' "$g" | tr '\n' ';') -> run /design for kind design, else /approve, with the user"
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
  HUB=1; ON_IDLE=wait; : > .autopilot/events.log; rm -f .autopilot/WAKE .autopilot/STOP
  loop >> .autopilot/live.log 2>&1 & lp=$!
  trap 'kill $lp 2>/dev/null; pkill -P $lp 2>/dev/null' EXIT
  say "hub: ticks run in background (tail -f .autopilot/live.log); events appear in the session ($RC_NAME)"
  hub_rules="You are the autopilot hub for this project: a chat front-end to a background tick loop. Events arrive from .autopilot/events.log (Monitor). Event: reply with ONE short line, no tool calls; 'gates waiting' → start /design (kind design) or /approve with the user. Messages from the user: (1) QUESTION (status, why, how, what's next, code) → answer directly, read-only (todo.md, .autopilot/, git log, grep/Read); be brief. (2) REQUEST TO DO SOMETHING → never do the work yourself and never edit source: run the /todo skill to plan it into todo.md (ungated unless it truly needs the user), then touch .autopilot/WAKE so the next tick runs it, and reply with the item id + 'queued'. When later events show its tick/agents finishing, say so in one line with the id. Design or open-ended asks → /design. (3) RELEASE words: 'merge' → /merge, 'deploy preview' → /deploy-preview, 'deploy prod/production' → /deploy-prod. Run them only on the user's explicit say-so, never chain or suggest-and-run; each confirms itself, then queues the act for the next tick (autopilot runs it in the background; 'now' runs it inline). Relay the 'release:' event when it lands. (4) If unsure which, ask one short question. Ticks are separate headless processes: never spawn agents for tick work."
  cl --model "${HUB_MODEL:-sonnet}" --append-system-prompt "$hub_rules" "Load the Monitor tool (ToolSearch select:Monitor) and arm it on: tail -n0 -F .autopilot/events.log (timeout_ms 1800000; re-arm whenever it expires). Then say 'hub ready' with the open-step count (grep -c '\\[ \\]' todo.md)." </dev/tty
  exit 0
fi
loop
