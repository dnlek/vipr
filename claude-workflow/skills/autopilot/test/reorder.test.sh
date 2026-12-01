#!/usr/bin/env bash
# Tests reorder.sh: each op + each reject reason against a golden todo.md.
set -u
D="$(cd "$(dirname "$0")/.." && pwd)"
fail=0
ok() { echo "ok - $1"; }
bad() { echo "FAIL - $1: $2"; fail=1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cd "$T" && mkdir -p .autopilot/commands
# golden has notes dated 2026-11-19: pin `date +%F` (other date calls pass through)
mkdir -p "$T/bin"; printf '#!/bin/sh\n[ "$1" = "+%%F" ] && { echo 2026-11-19; exit; }\nexec /bin/date "$@"\n' > "$T/bin/date"; chmod +x "$T/bin/date"; export PATH="$T/bin:$PATH"

cat >todo.md <<'EOF'
# todo

## Plan

1. [ ] **#1 — Alpha** (S; 2026-11-18). First.
   a. [x] **One** (S; sonnet; done).
   b. [~] **Two** (S; sonnet; failed review). Left: x.
      Test: t2.
   c. [ ] **Three** (S; sonnet; needs a).
      Test: t3.

2. [ ] **#2 — Beta** (S; 2026-11-18). Second.
   a. [ ] **Four** (S; sonnet).

3. [ ] **#3 — Gamma** (S; 2026-11-18). Third.
   a. [ ] **Five** (S; sonnet).

## Review
- [ ] something
EOF
BASE=$(sha1sum todo.md | cut -c1-12)
LONG=$(printf 'x%.0s' $(seq 1 501))
cat >.autopilot/commands/edits.jsonl <<EOF
{"op":"move","id":"#3","before":"#1","base":"$BASE"}
{"op":"move","id":"#1c","before":"#1b"}
{"op":"skip","id":"#2a"}
{"op":"retry","id":"#1b"}
{"op":"note","text":"add dark mode"}
{"op":"bogus","id":"#1"}
{"op":"skip","id":"#9a"}
{"op":"move","id":"#1a","before":"#2a"}
{"op":"note","text":"$LONG"}
{"op":"move","id":"#2","before":"#7","base":"deadbeef0000"}
EOF
out=$(bash "$D/reorder.sh")
[ "$out" = "5 applied, 5 rejected" ] && ok "stdout line" || bad "stdout" "$out"
diff -u "$D/test/golden/reorder.todo.md" todo.md >/dev/null && ok "todo.md matches golden" || { bad "golden" ""; diff -u "$D/test/golden/reorder.todo.md" todo.md | head -30; }
R=.autopilot/edits-result.jsonl
got=$(jq -r '[.status, .why] | join("|")' $R | paste -sd,)
want="applied|,applied|,applied|,applied|,applied|,rejected|unknown op,rejected|id not found,rejected|cross-item step move,rejected|note too long,rejected|stale base: before target gone"
[ "$got" = "$want" ] && ok "result statuses" || bad "statuses" "$got"
jq -e 'all(.[]; (.ts|length)>0)' -s $R >/dev/null && ok "ts present" || bad "ts" ""
[ ! -s .autopilot/commands/edits.jsonl ] && ok "edits truncated" || bad "truncate" ""
out=$(bash "$D/reorder.sh"); [ "$out" = "0 applied, 0 rejected" ] && ok "empty run" || bad "empty" "$out"

# move-to-end: empty/missing before appends last, renumbers
cat >todo.md <<'EOT'
# todo

## Plan

1. [ ] **#1 — A** (S).
   a. [ ] **One** (S).
   b. [ ] **Two** (S).

2. [ ] **#8 — B** (S).

3. [ ] **#9 — C** (S).

## Review
EOT
rm -f .autopilot/edits-result.jsonl
cat >.autopilot/commands/edits.jsonl <<'EOT'
{"op":"move","id":"#8","before":""}
{"op":"move","id":"#1a"}
EOT
out=$(bash "$D/reorder.sh")
[ "$out" = "2 applied, 0 rejected" ] && ok "move-to-end applied" || bad "move-to-end" "$out"
exp=$(printf '%s\n' '# todo' '' '## Plan' '' '1. [ ] **#1 — A** (S).' '   b. [ ] **Two** (S).' '   a. [ ] **One** (S).' '' '2. [ ] **#9 — C** (S).' '' '3. [ ] **#8 — B** (S).' '' '## Review')
[ "$(cat todo.md)" = "$exp" ] && ok "move-to-end order+renumber" || { bad "move-to-end result" ""; diff <(echo "$exp") todo.md; }
printf '# todo\n\n## Plan\n\n## Review\n' >todo.md
jq -nc --arg t 'a\nb\\c' '{op:"note",text:$t}' >.autopilot/commands/edits.jsonl
bash "$D/reorder.sh" >/dev/null
grep -qF -- '- a\nb\\c (board, ' todo.md && sed -n '/^## Inbox/,/^## Review/p' todo.md | grep -qF 'a\nb\\c' && ok "note keeps backslashes literally" || { bad "note backslashes" ""; cat todo.md; }

# form B: "## #N" headers, "- [ ] **a. Name**" bullets, multi-char letters, "#N b5" id form
cat >todo.md <<'EOT'
# todo

## #11577 Alpha
- [ ] **a. One** (S).
- [ ] **b5. Two** (S).
  Test: t2.
- [~] **c. Three** (S; failed review). Left: x.
  Test: t3.

## #11578 Beta
- [ ] **a. Four** (S).
EOT
rm -f .autopilot/edits-result.jsonl
cat >.autopilot/commands/edits.jsonl <<'EOT'
{"op":"skip","id":"#11577b5"}
{"op":"move","id":"#11577 c","before":"#11577a"}
{"op":"retry","id":"#11577 c"}
{"op":"skip","id":"#11577b5"}
{"op":"move","id":"#11577a","before":"#11578a"}
EOT
out=$(bash "$D/reorder.sh")
[ "$out" = "4 applied, 1 rejected" ] && ok "form B ops counts" || bad "form B counts" "$out"
exp=$(printf '%s\n' '# todo' '' '## #11577 Alpha' '- [ ] **c. Three** (S). Left: x.' '  Test: t3.' '- [ ] **a. One** (S).' '- [-] **b5. Two** (S).' '  Test: t2.' '' '## #11578 Beta' '- [ ] **a. Four** (S).')
[ "$(cat todo.md)" = "$exp" ] && ok "form B skip/move/retry" || { bad "form B result" ""; diff <(echo "$exp") todo.md; }
exit $fail
