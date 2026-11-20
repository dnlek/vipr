#!/usr/bin/env bash
# render.sh: fixture state -> .autopilot/board.html
set -eu
R="$(cd "$(dirname "$0")/.." && pwd)/render.sh"
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT; cd "$D"
mkdir -p .autopilot/commands
echo '{"op":"move","id":"#1 b","result":"applied"}' > .autopilot/commands/edits-result.jsonl
cat > state.json <<'J'
{"base":"abc123def456","done":[{"id":"#1 e","name":"Done </script>"}],"running":[{"id":"#1 a","desc":"x","since":1}],"queue":[{"id":"#1 b","name":"Waiter","meta":"(S)"}],"blocked":[{"id":"#1 c","name":"Gated","why":"gated"}],"usage":{"five":{"pct":1,"cap":80},"week":{"pct":2,"cap":85}}}
J
export STATE_CMD='cat state.json'
bash "$R" >/dev/null
H=.autopilot/board.html
fail() { echo "FAIL: $*"; exit 1; }
[ -s $H ] || fail "no board.html"
for h in Done Running Next Blocked; do grep -q "<h2>$h " $H || fail "heading $h"; done
python3 -I - <<'PY' || fail "embedded json"
import re,json
h=open(".autopilot/board.html").read()
m=re.search(r'<script type="application/json" id="state">(.*?)</script>',h,re.S)
d=json.loads(m.group(1))
assert d["base"]=="abc123def456" and d["done"][0]["name"]=="Done </script>"
assert d["edits"][0]["result"]=="applied"
PY
grep -q 'db\.' $H || fail "no db usage"
if grep -qi 'fetch(' $H; then fail "page still POSTs/fetches"; fi
hosts=$(grep -oE '<script[^>]*src=["'"'"']?https?://[^/"'"'"' >]+' $H | grep -oE 'https?://[^/"'"'"' >]+' || true)
for x in $hosts; do case "$x" in https://cdn.jsdelivr.net|https://cdnjs.cloudflare.com|https://unpkg.com) ;; *) fail "host $x";; esac; done
echo PASS
