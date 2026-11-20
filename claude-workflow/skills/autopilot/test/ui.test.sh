#!/usr/bin/env bash
# Test ui.py: key gating, /state.json passthrough, / serves HTML.
set -u
D="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"
cat > "$T/state.sh" <<'S'
#!/usr/bin/env bash
echo '{"slots":4,"running":[],"tick":null,"queue":[],"blocked":[],"review":0,"gates":0,"questions":0,"releases":[],"stop":false,"usage":{"five":{"pct":1,"cap":80},"week":{"pct":2,"cap":85}},"log":[]}'
S
PORT=$((20000 + RANDOM % 20000))
STATE_CMD="bash $T/state.sh" python3 "$D/ui.py" --port "$PORT" --dir "$T" > "$T/out" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null; rm -rf "$T"' EXIT
for _ in $(seq 50); do grep -q 'key=' "$T/out" 2>/dev/null && break; sleep 0.1; done
URL=$(grep -o 'http://[^ ]*' "$T/out" | head -1)
KEY=${URL##*key=}; PORT=$(echo "$URL" | sed -E 's|http://[^:]+:([0-9]+)/.*|\1|')
B="http://127.0.0.1:$PORT"
fail() { echo "FAIL: $*"; cat "$T/out"; exit 1; }
[ -n "$KEY" ] || fail "no url printed"
c=$(curl -s -o /dev/null -w '%{http_code}' "$B/state.json"); [ "$c" = 403 ] || fail "nokey state $c"
c=$(curl -s -o /dev/null -w '%{http_code}' "$B/"); [ "$c" = 403 ] || fail "nokey / $c"
c=$(curl -s -o /dev/null -w '%{http_code}' "$B/state.json?key=bad"); [ "$c" = 403 ] || fail "badkey $c"
curl -s "$B/state.json?key=$KEY" | python3 -c '
import json,sys
d=json.load(sys.stdin)
for k in "slots running tick queue blocked review gates questions releases stop usage log".split(): assert k in d,k
' || fail "state json"
curl -s "$B/?key=$KEY" | grep -qi '<html' || fail "html"
curl -s -D- -o /dev/null "$B/?key=$KEY" | grep -qi '^set-cookie' || fail "cookie"
c=$(curl -s -o /dev/null -w '%{http_code}' -b "key=$KEY" "$B/state.json"); [ "$c" = 200 ] || fail "cookie auth $c"
H='Content-Type: application/json'
post() { curl -s -o /dev/null -w '%{http_code}' -X POST "$@"; }
E="$T/.autopilot/commands/edits.jsonl"
MV='{"op":"move","id":"#3 a","before":"#4","base":"abc123"}'
c=$(post -H "$H" -d "$MV" "$B/edit"); [ "$c" = 403 ] || fail "post nokey $c"
c=$(post -H "$H" -d "$MV" "$B/edit?key=bad"); [ "$c" = 403 ] || fail "post badkey $c"
c=$(post -H "$H" "$B/wake"); [ "$c" = 403 ] || fail "wake nokey $c"
[ ! -e "$E" ] && [ ! -e "$T/.autopilot/WAKE" ] || fail "unauth wrote"
c=$(post -H 'Content-Type: text/plain' -d "$MV" "$B/edit?key=$KEY"); [ "$c" = 400 ] || fail "ctype $c"
c=$(post -H "$H" -d '{"op":"rm","id":"#3"}' "$B/edit?key=$KEY"); [ "$c" = 400 ] || fail "bad op $c"
c=$(post -H "$H" -d '{"op":"skip","id":"#3; rm -rf /"}' "$B/edit?key=$KEY"); [ "$c" = 400 ] || fail "bad id $c"
c=$(post -H "$H" -d '{"op":"skip","id":"#3\n"}' "$B/edit?key=$KEY"); [ "$c" = 400 ] || fail "newline id $c"
c=$(post -H "$H" -d "{\"op\":\"note\",\"text\":\"$(printf 'x%.0s' $(seq 501))\"}" "$B/edit?key=$KEY"); [ "$c" = 400 ] || fail "long note $c"
c=$(post -H "$H" -d 'notjson' "$B/edit?key=$KEY"); [ "$c" = 400 ] || fail "bad json $c"
[ ! -e "$E" ] || fail "invalid wrote"
c=$(post -H "$H" -d "$MV" "$B/edit?key=$KEY"); [ "$c" = 200 ] || fail "move $c"
c=$(post -H "$H" -b "key=$KEY" -d '{"op":"note","text":"hi"}' "$B/edit"); [ "$c" = 200 ] || fail "note cookie $c"
[ "$(wc -l < "$E")" = 2 ] || fail "edits lines"
head -1 "$E" | python3 -c '
import json,sys
d=json.load(sys.stdin)
assert (d["op"],d["id"],d["before"],d["base"])==("move","#3 a","#4","abc123"),d
' || fail "edit line"
c=$(post -H "$H" -d '{}' "$B/wake?key=$KEY"); [ "$c" = 200 ] || fail "wake $c"
[ -e "$T/.autopilot/WAKE" ] || fail "WAKE missing"
printf '{"n":1}\n{"n":2}\n{"n":3}\n{"n":4}\n{"n":5}\n{"n":6}\n' > "$T/.autopilot/edits-result.jsonl"
[ "$(curl -s "$B/edits?key=$KEY" | python3 -c 'import json,sys;print(",".join(str(r["n"]) for r in json.load(sys.stdin)))')" = 2,3,4,5,6 ] || fail "edits last 5"
P=$(curl -s "$B/?key=$KEY")
for h in Done Running Next Blocked; do echo "$P" | grep -q "<h2>$h" || fail "heading $h"; done
echo PASS
