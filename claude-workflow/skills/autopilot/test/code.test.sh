#!/usr/bin/env bash
# code sensor: one finding per failing command, pure JSON on stdout. Temp repos only.
s=$(dirname "$(readlink -f "$0")")/../sensors/code.sh
f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
mk() { d=$(mktemp -d); cd "$d" || exit 1; git init -q .; }
ci() { git add -A; git -c user.email=a@b -c user.name=t commit -q -m i; }

mk; printf '{"name":"x","scripts":{"test":"echo error boom 3; exit 1"}}\n' > package.json; ci
o=$(bash "$s" 2>/dev/null)
chk "node fail count" "$(jq length <<<"$o")" 1
chk "node fail fields" "$(jq -r '.[0]|[.kind,.tag,.impact,.effort,.confidence]|join(",")' <<<"$o")" "bug,safe,4,2,0.9"
chk "node fp prefix" "$(jq -r '.[0].fp|startswith("code-npm-test-")' <<<"$o")" true

mk; mkdir test; printf 'echo bad\nexit 1\n' > test/x.test.sh; ci
o=$(bash "$s" 2>/dev/null)
chk "shell fail count" "$(jq length <<<"$o")" 1
chk "shell names test" "$(jq -r '.[0].title|contains("test/x.test.sh")' <<<"$o")" true

mk; mkdir test; printf 'exit 0\n' > test/x.test.sh; printf '{"scripts":{"test":"true"}}\n' > package.json; ci
chk "green" "$(bash "$s" 2>/dev/null)" "[]"

mk; printf 'if then\n' > bad.sh; ci
chk "bash -n fail" "$(bash "$s" 2>/dev/null | jq length)" 1

mk; printf '{"scripts":{"test":"echo error boom 3; exit 1"}}\n' > package.json; ci
a=$(bash "$s" 2>/dev/null | jq -r '.[0].fp')
mk; printf '{"scripts":{"test":"echo error boom 77; exit 1"}}\n' > package.json; ci
b=$(bash "$s" 2>/dev/null | jq -r '.[0].fp')
chk "same failure same fp (digits stripped)" "$a" "$b"

[ $f = 0 ] && echo ok
exit $f
