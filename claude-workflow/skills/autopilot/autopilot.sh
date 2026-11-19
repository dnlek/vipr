#!/usr/bin/env bash
# Usage: autopilot.sh [init|status] [project-dir]  (dir defaults to CWD)   Stop: touch .autopilot/STOP
# Env: BRANCH=current (work on the checked-out branch instead of autopilot/<date>; never main/master); FIVE_CAP (% of 5h window, default 80) and WEEK_CAP (% of weekly, default 85) pause the loop until the window resets; ONCE=1 (single tick); ON_IDLE=quit|repl|wait (default quit; repl opens interactive /approve when gates wait); IDLE_SLEEP (s, 3600, wait only), LIMIT_SLEEP (s, 1800), MODEL (haiku)
set -u
sub=""; case "${1:-}" in init|status) sub=$1; shift;; esac
cd "${1:-.}" || exit 1
[ -n "$sub" ] && exec claude -p "/autopilot $sub" --model "${MODEL:-haiku}" --permission-mode acceptEdits --allowedTools "Bash(git *) Bash(ls *) Bash(grep *)"
mkdir -p .autopilot
# usage.json = latest rate_limit_event windows {five_hour,seven_day:{utilization,resetsAt}}; stale (reset passed) counts as 0
pct() { jq -r --arg k "$1" --argjson n "$(date +%s)" '(.[$k] // {}) | if (.resetsAt // 0) > $n then ((.utilization // 0)*1000|floor/10) else 0 end' .autopilot/usage.json 2>/dev/null || echo 0; }
reset_in() { jq -r --arg k "$1" --argjson n "$(date +%s)" '((.[$k].resetsAt // $n) - $n + 5)' .autopilot/usage.json 2>/dev/null || echo 3600; }
while [ ! -e .autopilot/STOP ]; do
  u5=$(pct five_hour); u7=$(pct seven_day)
  for w in "five_hour ${FIVE_CAP:-80} $u5" "seven_day ${WEEK_CAP:-85} $u7"; do
    set -- $w
    if awk "BEGIN{exit !($3 >= $2)}"; then
      echo "[$(date +%H:%M:%S)] $1 usage $3% >= cap $2%; sleeping $(( $(reset_in $1) / 60 )) min until reset"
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
  b5=$u5; b7=$u7
  raw=.autopilot/last-tick.jsonl
  echo "[$(date +%H:%M:%S)] tick start"
  claude -p "/autopilot" --model "${MODEL:-haiku}" \
    --max-budget-usd "${TICK_BUDGET:-1.5}" \
    --permission-mode acceptEdits \
    --allowedTools "Bash(npm *) Bash(npx *) Bash(git *) Bash(grep *) Bash(ls *) Bash(curl *) Bash(wrangler *)" \
    --output-format stream-json --verbose 2>&1 | tee "$raw" | jq -rR --unbuffered -f "$(dirname "$(readlink -f "$0")")/progress.jq"
  rc=${PIPESTATUS[0]}
  out=$(jq -r 'select(.type=="result") | .result // empty' "$raw" 2>/dev/null)
  jq -c 'select(.type=="rate_limit_event") | .rate_limit_info.unifiedWindows' "$raw" 2>/dev/null | tail -1 > .autopilot/usage.new && [ -s .autopilot/usage.new ] && mv .autopilot/usage.new .autopilot/usage.json
  u5=$(pct five_hour); u7=$(pct seven_day)
  d5=$(awk "BEGIN{d=$u5-$b5; print (d<0 ? $u5 : d)}"); d7=$(awk "BEGIN{d=$u7-$b7; print (d<0 ? $u7 : d)}")  # window reset mid-tick -> whole new value
  jq -nc --arg ts "$(date -u +%FT%TZ)" --argjson a "$u5" --argjson b "$u7" --argjson d5 "$d5" --argjson d7 "$d7" --arg w "$(printf '%s' "$out" | tail -1)" '{ts:$ts,five_hour:$a,seven_day:$b,d5:$d5,d7:$d7,what:$w}' >> .autopilot/cost.jsonl
  # autopilot's own share of the current windows = sum of tick deltas since each window opened (resetsAt - 5h / - 7d)
  s5=$(jq -s --argjson t "$(jq '.five_hour.resetsAt-18000' .autopilot/usage.json)" '[.[]|select(((.ts|try fromdate catch 0)>$t))|.d5//0]|add//0|.*10|round/10' .autopilot/cost.jsonl 2>/dev/null)
  s7=$(jq -s --argjson t "$(jq '.seven_day.resetsAt-604800' .autopilot/usage.json)" '[.[]|select(((.ts|try fromdate catch 0)>$t))|.d7//0]|add//0|.*10|round/10' .autopilot/cost.jsonl 2>/dev/null)
  echo "  tick used: 5h +${d5}% | week +${d7}%   autopilot so far: 5h ${s5:-0}% | week ${s7:-0}%   (total now: 5h ${u5}%/${FIVE_CAP:-80} | week ${u7}%/${WEEK_CAP:-85})"
  printf '%s %s\n' "$(date -Is)" "$(printf '%s' "$out" | tail -1)" | tee -a .autopilot/runner.log
  if printf '%s' "$out" | grep -qiE 'usage limit|rate limit|limit reached|overloaded'; then sleep "${LIMIT_SLEEP:-1800}"
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: STOP'; then break
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: WORKED'; then sleep 5
  else  # IDLE: quit (default) | repl (open /approve if gates are waiting, else quit) | wait (sleep IDLE_SLEEP, poll again)
    case "${ON_IDLE:-quit}" in
      wait) sleep "${IDLE_SLEEP:-3600}" ;;
      repl) echo "[$(date +%H:%M:%S)] idle"; ls .autopilot/gates/*.md >/dev/null 2>&1 && exec claude "/approve"; break ;;
      *)    echo "[$(date +%H:%M:%S)] idle: nothing to do (ON_IDLE=wait to keep polling, repl to review gates)"; break ;;
    esac
  fi
  [ -n "${ONCE:-}" ] && break
  [ $rc -ne 0 ] && sleep 60
done
