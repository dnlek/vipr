#!/usr/bin/env bash
# deps sensor: stubbed npm/uv/uvx on PATH emit fixture JSON. Temp repos only.
s=$(dirname "$(readlink -f "$0")")/../sensors/deps.sh
f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
mk() { d=$(mktemp -d); cd "$d" || exit 1; git init -q .; mkdir bin; PATH="$d/bin:$ORIG"; }
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "bin/$1"; chmod +x "bin/$1"; }
ORIG=$PATH

NPM='case "$1" in audit) echo "$AUDIT";; outdated) echo "$OUTDATED"; exit 1;; esac'

mk; printf '{"name":"x"}\n' > package.json; stub npm "$NPM"
export AUDIT='{"vulnerabilities":{"lodash":{"name":"lodash","severity":"high"},"minorpkg":{"name":"minorpkg","severity":"low"}}}' OUTDATED='{}'
o=$(bash "$s" 2>/dev/null)
chk "audit count (low ignored)" "$(jq length <<<"$o")" 1
chk "audit fields" "$(jq -r '.[0]|[.fp,.kind,.tag,.impact]|join(",")' <<<"$o")" "deps-lodash-audit,security,safe,4"

export AUDIT='{"vulnerabilities":{}}' OUTDATED='{"left":{"current":"1.0.0","wanted":"1.0.1","latest":"1.2.0"},"big":{"current":"1.4.0","wanted":"1.4.0","latest":"2.0.0"}}'
o=$(bash "$s" 2>/dev/null)
chk "outdated count" "$(jq length <<<"$o")" 2
chk "minor safe" "$(jq -r '.[]|select(.fp=="deps-left-outdated")|[.kind,.tag,.impact]|join(",")' <<<"$o")" "deps,safe,2"
chk "major never_auto" "$(jq -r '.[]|select(.fp=="deps-big-major")|[.tag,.impact]|join(",")' <<<"$o")" "never_auto,2"

mk; printf '[project]\nname="x"\n' > pyproject.toml; : > uv.lock
stub uv 'echo "$UVOUT"'
stub uvx 'echo "$PIPAUDIT"; exit 1'
export UVOUT='[{"name":"req","version":"2.0.0","latest_version":"2.1.0"},{"name":"old","version":"1.0.0","latest_version":"3.0.0"}]' PIPAUDIT='{"dependencies":[{"name":"flask","version":"1.0","vulns":[{"id":"PYSEC-1"}]},{"name":"ok","version":"1","vulns":[]}]}'
o=$(bash "$s" 2>/dev/null)
chk "uv count" "$(jq length <<<"$o")" 3
chk "uv audit" "$(jq -r '.[]|select(.fp=="deps-flask-audit")|[.impact,.kind]|join(",")' <<<"$o")" "4,security"
chk "uv major" "$(jq -r '.[]|select(.fp=="deps-old-major")|.tag' <<<"$o")" never_auto
export PIPAUDIT='not json'
chk "pip-audit unusable skipped" "$(bash "$s" 2>/dev/null | jq length)" 2

mk
chk "no stack" "$(bash "$s" 2>/dev/null)" "[]"

[ $f = 0 ] && echo ok
exit $f
