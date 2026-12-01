#!/usr/bin/env bash
# sensors/self.sh against a fixture .autopilot/ dir
set -eu
H="$(cd "$(dirname "$0")/.." && pwd)"
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT; cd "$D"
bash "$H/sensors/self.sh" | jq -e '. == []' >/dev/null   # missing files -> clean
mkdir .autopilot
for i in 1 2 3; do echo "{\"ts\":\"2026-11-1$i\",\"id\":\"#$i\",\"result\":\"blocked\",\"reason\":\"pytest permission denied\"}"; done > .autopilot/outcomes.jsonl
echo '{"id":"#9","result":"blocked","reason":"unique thing"}' >> .autopilot/outcomes.jsonl
printf 'x\nTraceback (most recent call last):\n' > .autopilot/runner.log
a=$(bash "$H/sensors/self.sh"); b=$(bash "$H/sensors/self.sh")
jq -e 'type=="array" and length==2 and all(.[]; .fp|startswith("self-"))' <<<"$a" >/dev/null
[ "$a" = "$b" ] || { echo "unstable fps"; exit 1; }
jq -e '[.[]|select(.confidence==0.9)]|length==1' <<<"$a" >/dev/null
# step picked 3x without shipping
for i in 1 2 3; do echo "2026-11-2${i}T tick picked=#14 b sensor=none" >> .autopilot/log.md; done
bash "$H/sensors/self.sh" | jq -e 'length==3' >/dev/null
echo "self.test: ok"
