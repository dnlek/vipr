#!/usr/bin/env bash
# tidy.sh: todo.md tidy (close parents, archive old done, renumber)
S=$(dirname "$(readlink -f "$0")")/../tidy.sh; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; cd "$T" || exit 1
cat > todo.md <<'X'
# Todo

## Plan

000003a. [ ] **#30 — Parent all done** (M)
   a. [x] **One** (S; done 2026-11-10)
   b. [~] **Two** skipped
   c. [-] **Three**

7. [x] **#31 — Old archived** (S; done 2026-11-01)
   a. [x] **Z** (S; done 2026-11-01)

9. [x] **#32 — Old not in changelog** (S; done 2026-11-01)

12. [ ] **#33 — Open** (S)
   a. [ ] **Open step**

## Questions
X
printf 'shipped #31 thing\n' > CHANGELOG.md
TIDY_TODAY=2026-11-20 bash "$S" > out.txt
chk "count" "$(cat out.txt)" "5 changes"
chk "parent closed" "$(grep -c '^1\. \[x\] \*\*#30' todo.md)" 1
chk "archived gone" "$(grep -c '#31' todo.md)" 0
chk "archived present" "$(grep -c '#31' todo.done.md)" 1
chk "archived step moved" "$(grep -c '\*\*Z\*\*' todo.done.md)" 1
chk "not in changelog stays" "$(grep -c '^2\. \[x\] \*\*#32' todo.md)" 1
chk "renumbered" "$(grep -E '^[0-9]+\. ' todo.md | cut -d. -f1 | tr '\n' ' ')" "1 2 3 "
chk "open untouched" "$(grep -c '^3\. \[ \] \*\*#33' todo.md)" 1
chk "log" "$(wc -l < .autopilot/tidy.log | tr -d ' ')" 1
cp todo.md before.md; cp todo.done.md done.before
TIDY_TODAY=2026-11-20 bash "$S" > out.txt
chk "second run" "$(cat out.txt)" "0 changes"
cmp -s todo.md before.md || { echo "FAIL todo.md changed"; f=1; }
cmp -s todo.done.md done.before || { echo "FAIL done.md changed"; f=1; }
[ $f = 0 ] && echo "tidy: ok"; exit $f
