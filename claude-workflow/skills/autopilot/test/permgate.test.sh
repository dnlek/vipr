#!/usr/bin/env bash
# permgate.sh: permission packets written up front
p=$(dirname "$(readlink -f "$0")")/../permgate.sh
cd "$(mktemp -d)" || exit 1
git init -q . ; mkdir -p .autopilot .claude; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
cat > todo.md <<'T'
1. [ ] **#301 Scripts**
   a. [ ] **Run x** (S)
      Test: `node scripts/x.mjs`, `npm test`
   b. [ ] **Plain** (S)
      Test: `npx vitest run packages/x`
2. [~] **#302 Pages**
   c. [~] **Sync pages** (S)
      Blocked: executor's Bash calls (`node scripts/pull-page.mjs`, `du`) were denied
T
out=$(bash "$p"); want=$'gated #301 a\ngated #302 c'
chk "output" "$out" "$want"
chk "files" "$(ls .autopilot/gates | tr '\n' ' ')" "301-a.md 302-c.md "
chk "kind" "$(grep -c '^kind: permission$' .autopilot/gates/301-a.md)" 1
chk "rule a" "$(grep -c '^  - Bash(node scripts/x.mjs \*)$' .autopilot/gates/301-a.md)" 1
chk "ask a" "$(grep '^ask:' .autopilot/gates/301-a.md)" 'ask: Step #301 a Run x needs: Bash(node scripts/x.mjs *). Allow for autopilot?'
chk "evidence a" "$(grep '^evidence:' .autopilot/gates/301-a.md)" 'evidence: Test: `node scripts/x.mjs`, `npm test`'
chk "no retry a" "$(grep -c '^retry' .autopilot/gates/301-a.md)" 0
chk "rules c" "$(grep '^  - ' .autopilot/gates/302-c.md | tr '\n' '|')" '  - Bash(node scripts/pull-page.mjs *)|  - Bash(du *)|'
chk "retry c" "$(grep '^retry:' .autopilot/gates/302-c.md)" 'retry: yes'
chk "evidence c" "$(grep -c '^evidence: Blocked:' .autopilot/gates/302-c.md)" 1
chk "covered step" "$([ -e .autopilot/gates/301-b.md ] && echo yes)" ""
chk "second run" "$(bash "$p")" ""
[ $f = 0 ] && echo "permgate.test OK"; exit $f
