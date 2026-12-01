#!/usr/bin/env bash
# perms.sh: uncovered permission rules for one todo.md step
p=$(dirname "$(readlink -f "$0")")/../perms.sh
cd "$(mktemp -d)" || exit 1
git init -q . ; mkdir -p .autopilot .claude; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
cat > todo.md <<'T'
1. [ ] **#191 Tests**
   a. [ ] run it
      Test: `npx vitest run packages/x`, edits `packages/a/b.ts`
   b. [ ] next
2. [~] **#192 Pages**
   c. [~] sync pages
      Blocked: executor's Bash calls (`node scripts/pull-page.mjs`, `push-page.mjs`, `du`, `curl`) were denied
   d. [ ] other
      Test: `jq . x`
T
r() { bash "$p" "$@" | tr '\n' '|'; }
chk "covered by npx" "$(r '#191' a)" ""
chk "path ignored" "$(r 191a)" ""
want='Bash(node scripts/pull-page.mjs *)|Bash(node scripts/push-page.mjs *)|Bash(du *)|'
chk "blocked line" "$(r '#192' c)" "$want"
chk "one arg" "$(r '#192c')" "$want"
chk "other step unaffected" "$(r 192d)" ""
echo 'Bash(du *)' > .autopilot/allow.txt
chk "allow.txt" "$(r 192c)" 'Bash(node scripts/pull-page.mjs *)|Bash(node scripts/push-page.mjs *)|'
echo '{"permissions":{"allow":["Bash(node scripts/pull-page.mjs *)"]}}' > .claude/settings.local.json
chk "settings.local" "$(r 192c)" 'Bash(node scripts/push-page.mjs *)|'
echo '{"permissions":{"allow":["Bash(node scripts/pull-page.mjs *)","Bash(node scripts/push-page.mjs *)"]}}' > .claude/settings.local.json
chk "settings exact" "$(r 192c)" ""
[ $f = 0 ] && echo "perms.test OK"; exit $f
