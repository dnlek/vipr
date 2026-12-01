#!/usr/bin/env bash
# todo.awk: step/item/needs/precond parsers shared by autopilot scripts
a=$(dirname "$(readlink -f "$0")")/../todo.awk; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
st() { printf '%s\n' "$1" | awk -f "$a" -e '{ r=step($0); print r "|" S_LET "|" S_ST "|" S_TX }'; }
it() { printf '%s\n' "$1" | awk -f "$a" -e '{ r=item($0); print r "|" I_ID }'; }
nd() { printf '%s\n' "$1" | awk -f "$a" -e '{ SEEN["a"];SEEN["b"];SEEN["c"];SEEN["d"];SEEN["m"]; print "[" needs($0) "]|" N_FREE }'; }
pc() { printf '%s\n' "$1" | awk -f "$a" -e '{ p=precond($0); print (p!="" && length(p)<=40) ? "yes" : "no" }'; }

A='1|a| |**Name** (S; sonnet)'
chk "form A" "$(st '   a. [ ] **Name** (S; sonnet)')" "$A"
chk "form B" "$(st '- [ ] **a. Name** (S; sonnet)')" "$A"
chk "b5 done" "$(st '- [x] **b5. X**')" '1|b5|x|**X**'
chk "note not step" "$(st '   - **(note) 1c. x**')" '0|||'
chk "header not step" "$(st '## #11577 Pack')" '0|||'
chk "item ##" "$(it '## #11577 Pack')" '1|#11577'
chk "item numbered" "$(it '3. [ ] **#3 — T**')" '1|#3'
chk "item step no" "$(it '- [ ] **a. Name** (S)')" '0|'
chk "needs list" "$(nd '(M; needs b5, d)')" '[b5 d]|'
chk "needs and" "$(nd '(M; needs a, b and c)')" '[a b c]|'
chk "needs range" "$(nd '(M; needs a–c)')" '[a b c]|'
chk "needs range hyphen" "$(nd '(M; needs a-c; x)')" '[a b c]|'
chk "needs free" "$(nd '(M; needs a top-up)')" '[]|a top-up'
chk "needs none" "$(nd '(M; sonnet)')" '[]|'
ap='- [ ] **a. Pay** (S; approved 2026-11-19: Daniel tops up OpenRouter, check limit_remaining ≥ $1.20 first, stop if lower)'
chk "precond approval" "$(pc "$ap")" yes
chk "precond met" "$(pc "$ap precondition met 2026-11-30")" no
chk "precond outside clause" "$(pc '- [ ] **a. X** (S; approved 2026-11-19: ok) Delete the dictionary top-up')" no
chk "precond via needs" "$(printf '%s\n' '- [ ] **a. X** (S; needs a top-up)' | awk -f "$a" -e '{ needs($0); print precond($0) != "" ? "yes":"no" }')" yes
chk "item padded lettered" "$(it '000003a. [ ] **#174 — X**')" '1|#174'
chk "item padded" "$(it '000000. [ ] **#192 — Y**')" '1|#192'
chk "item first id" "$(it '## #11577 foo #3')" '1|#11577'
[ $f = 0 ] && echo "todo-awk: ok"; exit $f
