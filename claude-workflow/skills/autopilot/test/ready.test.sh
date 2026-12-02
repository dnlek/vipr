#!/usr/bin/env bash
# Tests ready.sh: announces "ready to test" / "ready to ship" once per item.
set -u
D="$(cd "$(dirname "$0")/.." && pwd)"
fail=0
ok() { echo "ok - $1"; }
bad() { echo "FAIL - $1: $2"; fail=1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT

mk() { # fresh fixture repo in $T/$1, cwd there
  rm -rf "$T/$1"; mkdir -p "$T/$1/.autopilot"; cd "$T/$1" || exit 1
  git init -q -b main; git config user.email t@t; git config user.name t
  cat > todo.md <<'M'
# todo
1. [ ] **#1 — Done thing** (M)
   a. [x] **A** (S; sonnet). Files: `a.sh`.
      Test: `t/a.sh` passes.
   b. [x] **B** (S; sonnet).
      Test: second line.
2. [ ] **#2 — Open thing** (M)
   a. [x] **A** (S)
   b. [ ] **B** (S)
3. [ ] **#3 — Half** (M)
   a. [x] **A** (S)
   b. [~] **B** (S)
M
  git add -A; git commit -qm init
}
ahead() { git switch -qc feat; echo x > f; git add f; git commit -qm f; }

mk a
out=$(bash "$D/ready.sh")
[ "$out" = "ready to test #1 Done thing: \`t/a.sh\` passes. second line." ] && ok "test line" || bad "test line" "$out"
[ -z "$(bash "$D/ready.sh")" ] && ok "second run silent (not ahead)" || bad "second run" "nonempty"
ahead
out=$(bash "$D/ready.sh")
[ "$out" = "ready to ship #1 Done thing: ask commit / push / merge / deploy preview" ] && ok "ship line" || bad "ship line" "$out"
[ -z "$(bash "$D/ready.sh")" ] && ok "ship once" || bad "ship once" "nonempty"

mk b; ahead; echo "#1 test" > .autopilot/ready.seen
echo '{"id":"#1a","result":"review"}' > .autopilot/outcomes.jsonl
[ -z "$(bash "$D/ready.sh")" ] && ok "review outcome blocks ship" || bad "review" "nonempty"
printf '%s\n' '{"id":"#1a","result":"review"}' '{"id":"#1a","result":"done"}' > .autopilot/outcomes.jsonl
bash "$D/ready.sh" | grep -q '^ready to ship #1' && ok "latest outcome wins" || bad "latest outcome" "no ship"

mk c; ahead; echo "#1 test" > .autopilot/ready.seen; echo dirty > g
[ -z "$(bash "$D/ready.sh")" ] && ok "dirty tree blocks ship" || bad "dirty" "nonempty"

mk d; ahead; echo "#1 test" > .autopilot/ready.seen   # item without any Test: line
printf '1. [ ] **#1 — No tests** (M)\n   a. [x] **A** (S)\n' > todo.md; git commit -qam notests   # keep tree clean so only the review check can block
echo '{"id":"#1a","result":"review"}' > .autopilot/outcomes.jsonl
[ -z "$(bash "$D/ready.sh")" ] && ok "no Test: line, review still blocks ship" || bad "no Test: line" "nonempty"

mk e; echo "#1" > .autopilot/ready.later
[ -z "$(bash "$D/ready.sh")" ] && ok "id in ready.later is skipped" || bad "ready.later" "nonempty"

mk f   # form B: ## #N header, "- [x] **a. Name**" steps
printf '# todo\n## #11577 — Form B thing\n- [x] **a. A** (S)\n  Test: `t/b.sh` passes.\n- [x] **b. B** (S)\n## #11578 — Other\n- [ ] **a. A** (S)\n  Test: nope\n' > todo.md
out=$(bash "$D/ready.sh")
[ "$out" = "ready to test #11577 Form B thing: \`t/b.sh\` passes." ] && ok "form B test line" || bad "form B test line" "$out"
[ -z "$(bash "$D/ready.sh")" ] && ok "form B announced once" || bad "form B once" "nonempty"

mk g   # auto-queue deliver: queued once, drain runs stub deliver.sh once per id
mkdir -p stub; cp "$D/ready.sh" "$D/todo.awk" stub/; printf '#!/usr/bin/env bash\necho "$@" >> "$PWD/argv.log"\n' > stub/deliver.sh
bash stub/ready.sh >/dev/null; bash stub/ready.sh >/dev/null
[ "$(cat .autopilot/deliver.queue)" = "#1" ] && ok "deliver.queue has id once" || bad "queue" "$(cat .autopilot/deliver.queue)"
bash stub/ready.sh drain; wait; sleep 0.3
[ "$(cat argv.log)" = "#1" ] && ok "deliver.sh run once per queued id" || bad "drain" "$(cat argv.log 2>&1)"
echo "#1 test" > .autopilot/ready.seen.x; rm .autopilot/ready.seen; bash stub/ready.sh >/dev/null   # re-announce: done id not re-queued
bash stub/ready.sh drain; sleep 0.3
[ "$(wc -l < argv.log)" = 1 ] && ok "done id not re-run" || bad "dedupe done" "$(cat argv.log)"

exit $fail
