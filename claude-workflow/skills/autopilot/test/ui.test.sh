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
echo PASS
