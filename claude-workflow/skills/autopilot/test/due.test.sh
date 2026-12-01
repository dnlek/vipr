#!/usr/bin/env bash
# due.sh: cooldowns (on-head-change/daily/weekly), yield multiplier, URL gating, skipped sensors
d=$(dirname "$(readlink -f "$0")")/../due.sh
cd "$(mktemp -d)" || exit 1
git init -q . && git -c user.email=a@b -c user.name=t commit -q --allow-empty -m i
mkdir -p .autopilot/sensors; f=0
for n in code ci self todo page live analytics deps; do : > .autopilot/sensors/$n.sh; done  # due.sh lists only sensors with a file
head=$(git rev-parse HEAD)
export DUE_TODAY=2026-11-30
cfg='{"sensors":{"index":"on-head-change","code":"on-head-change","page":"daily","live":"daily","analytics":"daily","deps":"weekly","learn":"weekly"},"yield":{"min_outcomes":5,"low":0.2,"high":0.6},"url":null}'
run() { printf '%s\n' "$cfg" > .autopilot/config.json; printf '%s\n' "$1" > .autopilot/state.json; bash "$d" | tr '\n' ' '; }
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }

chk "head changed" "$(run '{"last":{"code":"old"}}')" "code analytics deps "
chk "head same" "$(run "{\"last\":{\"code\":\"$head\"}}")" "analytics deps "
chk "daily 2d due, today not" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-28","deps":"2026-11-30"}}')" "analytics "
chk "daily 1d due" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-29","deps":"2026-11-30"}}')" "analytics "
chk "today not due" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-30"}}')" ""
chk "weekly 6d not due" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-24"}}')" ""
chk "weekly 7d due" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-23"}}')" "deps "
chk "low yield 2d not due" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-28","deps":"2026-11-30"},"yield":{"analytics":{"n":5,"ema":0.1}}}')" ""
chk "low yield 4d due" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-26","deps":"2026-11-30"},"yield":{"analytics":{"n":5,"ema":0.1}}}')" "analytics "
chk "low yield n<min ignored" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-28","deps":"2026-11-30"},"yield":{"analytics":{"n":4,"ema":0.1}}}')" "analytics "
chk "high yield weekly 4d due" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-26"},"yield":{"deps":{"n":5,"ema":0.9}}}')" "deps "
chk "high yield daily never below 1d" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-30"},"yield":{"analytics":{"n":5,"ema":0.9}}}')" ""
# URL: page/live due only with a URL
cfg=${cfg/\"url\":null/\"url\":\"http://x\"}
chk "url set" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-30"}}')" "page live "
cfg=${cfg/\"url\":\"http:\/\/x\"/\"url\":null}
printf 'http://127.0.0.1:9\n' > .autopilot/ui.url
chk "ui.url dead" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-30"}}')" ""
# missing config -> SKILL defaults
rm .autopilot/config.json .autopilot/ui.url; echo '{}' > .autopilot/state.json
chk "no config" "$(bash "$d" | tr '\n' ' ')" "code ci self todo analytics deps "
# sensor without .sh/.md -> never listed (would stay due forever)
rm .autopilot/sensors/deps.sh; chk "no sensor file skipped" "$(run '{"last":{"code":"'$head'","analytics":"2026-11-30","deps":"2026-11-01"}}')" ""
[ $f = 0 ] && echo "due.test OK"; exit $f
