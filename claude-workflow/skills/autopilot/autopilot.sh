#!/usr/bin/env bash
set -u
usage() { cat <<'EOF'
Usage: autopilot [init|status] [options] [project-dir]   (dir defaults to CWD)

  init                  create .autopilot/ with defaults
  status                print open steps, gates, usage
  (none)                run the tick loop. Stop: touch .autopilot/STOP

Options (each overrides the env var in brackets):
  --branch daily|current  daily: autopilot/<date> (default); current: stay on checked-out branch, never main/master [BRANCH]
  --on-idle quit|repl|ask|wait  when nothing to do: quit; repl opens /approve if gates wait, then exits; ask (default) opens /approve in a remote-control session (phone-reachable), then resumes ticking after you exit it; wait polls again [ON_IDLE]
  --once                  single tick [ONCE=1]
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
    init|status) sub=$1;;
    --once) ONCE=1;;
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
RC_NAME="autopilot-$(basename "$PWD")"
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
  b5=$u5; b7=$u7
  raw=.autopilot/last-tick.jsonl
  rule "tick $(date +%H:%M)"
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
  printf '%s  cost%s  tick 5h +%s%% wk +%s%%  %s│%s  autopilot 5h %s%% wk %s%%  %s│%s  total 5h %s%%/%s wk %s%%/%s\n' "$D" "$Z" "$d5" "$d7" "$D" "$Z" "${s5:-0}" "${s7:-0}" "$D" "$Z" "$u5" "${FIVE_CAP:-80}" "$u7" "${WEEK_CAP:-85}"
  printf '%s %s\n' "$(date -Is)" "$(printf '%s' "$out" | tail -1)" >> .autopilot/runner.log
  last=$(printf '%s' "$out" | tail -1); case "$last" in *WORKED*) col=$G;; *STOP*) col=$R;; *) col=$C;; esac; printf '%s  ▶ %s%s\n' "$col$B" "$last" "$Z"
  if printf '%s' "$out" | grep -qiE 'usage limit|rate limit|limit reached|overloaded'; then sleep "${LIMIT_SLEEP:-1800}"
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: STOP'; then break
  elif printf '%s' "$out" | grep -q 'AUTOPILOT: WORKED'; then sleep 5
  else  # IDLE: quit (default) | repl (open /approve if gates are waiting, else quit) | wait (sleep IDLE_SLEEP, poll again)
    case "${ON_IDLE:-ask}" in
      wait) sleep "${IDLE_SLEEP:-3600}" ;;
      ask) if ls .autopilot/gates/*.md >/dev/null 2>&1; then say "${Y}● blocked${Z}: opening /approve on remote control (${RC_NAME}); answer here or on your phone, exit to resume ticks"; claude --remote-control "$RC_NAME" "/approve" </dev/tty; ls .autopilot/gates/*.md >/dev/null 2>&1 && { echo "gates still open; stopping"; break; }
           else say "${G}✓ idle${Z}: nothing to do"; break; fi ;;
      repl) say idle; ls .autopilot/gates/*.md >/dev/null 2>&1 && exec claude --remote-control "$RC_NAME" "/approve"; break ;;
      *)    say "idle: nothing to do (--on-idle ask|wait|repl)"; break ;;
    esac
  fi
  [ -n "${ONCE:-}" ] && break
  [ $rc -ne 0 ] && sleep 60
done
