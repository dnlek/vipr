#!/usr/bin/env bash
# Tests slots.jq: in-flight Agent set tracking.
set -u
D="$(cd "$(dirname "$0")/.." && pwd)"
fail=0
ok() { echo "ok - $1"; }
bad() { echo "FAIL - $1: $2"; fail=1; }

start() { printf '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"%s","name":"Agent","input":{"subagent_type":"%s","description":"%s"}}]}}\n' "$1" "$2" "$3"; }
finish() { printf '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"%s","content":"done"}]}}\n' "$1"; }
run() { jq -nR --unbuffered -r -f "$D/slots.jq"; }

out=$({ start t1 coder "add a"; start t2 reviewer "check b"; start t3 coder "$(printf 'x%.0s' {1..100})"; finish t2; } | run)
last=$(printf '%s\n' "$out" | tail -1)
[ "$(jq 'length' <<<"$last")" = 2 ] && ok "2 in flight" || bad "2 in flight" "$last"
[ "$(jq -c '[.[].desc][0:1]' <<<"$last")" = '["coder: add a"]' ] && ok "desc" || bad "desc" "$last"
[ "$(jq '.[1].desc|length' <<<"$last")" = 87 ] && ok "desc truncated to 80" || bad "trunc" "$last"
[ "$(jq 'all(.[]; (.since|type)=="number" and .since==(.since|floor))' <<<"$last")" = true ] && ok "since int" || bad "since" "$last"
[ "$(jq -c '[.[].id]' <<<"$last")" = '["t1","t3"]' ] && ok "ids" || bad "ids" "$last"

out=$({ start t1 coder "a"; finish zzz; } | run)
[ "$(printf '%s\n' "$out" | wc -l)" = 1 ] && ok "unknown finish ignored" || bad "unknown finish" "$out"

out=$(printf '' | run)
[ -z "$out" ] && ok "empty input -> no output" || bad "empty" "$out"

exit $fail
