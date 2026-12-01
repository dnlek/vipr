#!/usr/bin/env bash
# sense.sh + stack.sh against a temp git repo with fixture sensors
set -eu
H="$(cd "$(dirname "$0")/.." && pwd)"
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT; cd "$D"
git init -q; git config user.email t@t; git config user.name t
mkdir -p .autopilot/sensors
echo '{"seen":["fp-a"],"last":{}}' > .autopilot/state.json
echo '{"sensors":{"two":"on-head-change"}}' > .autopilot/config.json
cat > .autopilot/sensors/two.sh <<'S'
echo '[{"fp":"fp-a","kind":"bug"},{"fp":"fp-b","kind":"bug"}]'
S
cat > .autopilot/sensors/both.sh <<'S'
echo raw-output
S
echo 'interpret' > .autopilot/sensors/both.md
cat > .autopilot/sensors/bad.sh <<'S'
echo 'not json at all'; echo second
S
git add -A; git commit -qm init

# static: 1 of 2 findings survives Seen filter
[ "$(bash "$H/sense.sh" two)" = "static 1" ]
jq -e 'length==1 and .[0].fp=="fp-b"' .autopilot/sense/two.json >/dev/null
jq -e --arg h "$(git rev-parse HEAD)" '.last.two==$h and .seen==["fp-a"]' .autopilot/state.json >/dev/null

# script + md -> llm, raw output kept
[ "$(bash "$H/sense.sh" both)" = "llm" ]
[ "$(cat .autopilot/sense/both.out)" = "raw-output" ]
jq -e --arg d "$(date +%F)" '.last.both==$d' .autopilot/state.json >/dev/null

# garbage, no md -> broken finding
[ "$(bash "$H/sense.sh" bad)" = "static 1" ]
jq -e '.[0].fp=="sensor-bad-broken" and .[0].evidence=="not json at all"' .autopilot/sense/bad.json >/dev/null

# stack
[ "$(bash "$H/stack.sh")" = shell ]  # fixture sensors are tracked .sh
echo '{}' > package.json; : > pyproject.toml; echo 'echo' > x.sh; git add -A
[ "$(bash "$H/stack.sh" | tr '\n' ' ')" = "node uv shell " ]
echo ok
