#!/usr/bin/env bash
# gitscan.sh: uncommitted-work watchdog
S=$(dirname "$(readlink -f "$0")")/../gitscan.sh; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; cd "$T" || exit 1
git init -q . && git config user.email t@t && git config user.name t
echo a > base; git add base; git commit -qm init
# 3 fresh untracked -> nothing
for i in 1 2 3; do echo x > f$i; done
chk "fresh" "$(bash "$S")" ""
# 16 dirty
for i in $(seq 4 16); do echo x > f$i; done
chk "count" "$(bash "$S")" "dirty: 16 files (oldest 0h), 16 untracked → /deliver"
# .autopilot ignored in untracked
rm f*; mkdir -p .autopilot; echo x > .autopilot/s; echo y > f1
chk "autopilot" "$(bash "$S")" ""
# age + ids
touch -d '-30 hours' f1
cat > todo.md <<'Y'
## Plan
1. [ ] **#21 — A** (M)
   a. [x] **One** (S)
      Files: `other`, `f1`
   b. [ ] **Two** (S)
      Files: `f2`
2. [x] **#17 — B** (S)
   a. [x] **Z** (S) Files: `f1`
3. [ ] **#9 — C** (S)
   a. [ ] **Open** (S)
      Files: `f1`
Y
git add todo.md; git commit -qm t; echo more >> todo.md; touch -d '-30 hours' todo.md
chk "age" "$(MAX_DIRTY=1 bash "$S")" "dirty: 2 files (oldest 30h, #21 #17), 1 untracked → /deliver"
chk "age only" "$(bash "$S")" "dirty: 2 files (oldest 30h, #21 #17), 1 untracked → /deliver"
# unpushed
git checkout -q -- todo.md; rm f1
git init -q --bare "$T.remote" && git remote add origin "$T.remote"; git push -q -u origin HEAD 2>/dev/null
chk "synced" "$(bash "$S")" ""
for i in 1 2 3; do git commit -q --allow-empty -m c$i; done
chk "unpushed ok" "$(bash "$S")" ""
chk "unpushed" "$(MAX_UNPUSHED=2 bash "$S")" "dirty: 0 files (oldest 0h), 3 unpushed → /deliver"
rm -rf "$T.remote"
exit $f
