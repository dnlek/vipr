#!/usr/bin/env bash
# reload_check: changed script -> exec fresh copy once, between ticks; syntax error -> skip once, keep going
src=$(dirname "$(readlink -f "$0")")/../autopilot.sh
cd "$(mktemp -d)" || exit 1; mkdir -p .autopilot
f=0; chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
# temp copy stands in for autopilot.sh: v1 is the "running" code, rewrites become the "new" code
me=$PWD/ap.sh; ORIG_ARGS=(loop --once)
printf '#!/usr/bin/env bash\necho "v1 $*"\n' > "$me"; chmod +x "$me"
eval "$(sed -n '/^ev() {/p;/^reload_check() {/,/^}/p' "$src")"
HUB=1; m0=$(stat -c %Y "$me"); mbad=
bump() { sleep 1.1; printf '%s\n' "$1" > "$me"; }   # mtime has 1s resolution

reload_check; [ ! -e .autopilot/events.log ] || { echo "FAIL unchanged: event written"; f=1; }

bump '#!/usr/bin/env bash
if ( then'   # syntax error
reload_check; reload_check; reload_check
chk "broken: one skipped event" "$(grep -c 'reload skipped: syntax error' .autopilot/events.log)" 1
chk "broken: no reload" "$(grep -c 'reload: ' .autopilot/events.log)" 0

bump '#!/usr/bin/env bash
echo "v2-marker $* reload=${AP_RELOAD:-}"'
out=$( (reload_check; echo "NOT-EXECED") )
chk "fixed: new code ran with orig args" "$out" "v2-marker loop --once reload=1"
chk "fixed: one reload event" "$(grep -c 'reload: autopilot.sh changed' .autopilot/events.log)" 1

# wiring: loop() calls it at the top of an iteration, not mid-tick; hub exports env
grep -A2 '^while \[ ! -e .autopilot/STOP \]' "$src" | grep -q '^  reload_check' || { echo "FAIL loop wiring"; f=1; }
grep -q 'export HUB=1 ON_IDLE=wait' "$src" || { echo "FAIL hub export"; f=1; }
[ $f = 0 ] && echo "reload ok"; exit $f
