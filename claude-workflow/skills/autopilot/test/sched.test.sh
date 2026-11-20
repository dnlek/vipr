#!/usr/bin/env bash
# Tests sched.sh: picker over fixture state JSON + todo.md.
set -u
D="$(cd "$(dirname "$0")/.." && pwd)"
fail=0
ok() { echo "ok - $1"; }
bad() { echo "FAIL - $1: $2"; fail=1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; cd "$T"

cat > todo.md <<'M'
# todo
## Plan
1. [ ] **#1 — x** (M)
   a. [ ] **A** (S; sonnet). Files: `src/a/x.sh`. Reuse: none.
   b. [ ] **B** (S; sonnet). Files: `src/b/y.sh`, `docs/b.md`.
   c. [ ] **C** (S; sonnet). Files: `src/a`. Reuse: x.
   d. [ ] **D** (S; sonnet): no file list here.
   e. [ ] **E** (S; sonnet). Files: `src/e.sh`.
2. [ ] **#11 — y** (M)
   j. [ ] **J** (S; sonnet). Files: `src/j.sh`.
M
# st <queue ids...> ; env RUN (json array), P5, P7
st() {
  local q; q=$(printf '%s\n' "$@" | jq -R '{id:.,name:"n",meta:"S"}' | jq -sc .)
  jq -nc --argjson q "$q" --argjson r "${RUN:-[]}" --argjson p5 "${P5:-10}" --argjson p7 "${P7:-10}" \
    '{slots:4,running:$r,queue:$q,usage:{five:{pct:$p5,cap:80},week:{pct:$p7,cap:85}}}'
}
pick() { st "$@" | bash "$D/sched.sh" | paste -sd, -; }
chk() { [ "$2" = "$3" ] && ok "$1" || bad "$1" "got '$2' want '$3'"; }

chk "disjoint -> both" "$(pick '#1 a' '#1 b')" '#1 a,#1 b'
chk "overlap -> one" "$(pick '#1 a' '#1 c' '#1 b')" '#1 a,#1 b'
chk "no Files alone" "$(pick '#1 d' '#1 a')" '#1 d'
chk "no Files after picked -> skipped" "$(pick '#1 a' '#1 d')" '#1 a'
chk "usage five >= cap -> none" "$(P5=80 pick '#1 a' '#1 b')" ''
chk "usage week >= cap -> none" "$(P7=90 pick '#1 a')" ''
R='[{"id":"t1","desc":"x"},{"id":"t2","desc":"x"},{"id":"t3","desc":"x"},{"id":"t4","desc":"x"}]'
chk "4 running -> none" "$(RUN=$R pick '#1 a')" ''
R='[{"id":"t1","desc":"code-writer: #1 a"},{"id":"t2","desc":"x"},{"id":"t3","desc":"x"}]'
chk "slots-running limit" "$(RUN=$R pick '#1 b' '#1 e')" '#1 b'
R='[{"id":"t1","desc":"code-writer: #1 a work"}]'
chk "overlap with running" "$(RUN=$R pick '#1 c' '#1 e')" '#1 e'
chk "no Files blocked by running" "$(RUN=$R pick '#1 d' '#1 e')" '#1 e'
# permission packet for a step -> not picked until the packet is cleared
mkdir -p .autopilot/gates; printf -- '---\nkind: permission\n---\n' > .autopilot/gates/11-j.md
chk "permission packet -> not picked" "$(pick '#11 j' '#1 a')" '#1 a'
rm .autopilot/gates/11-j.md
chk "packet removed -> picked" "$(pick '#11 j' '#1 a')" '#11 j,#1 a'
# starved.sh: 4 slots, 1 picked, blocked = 2 gated (#1 g2 unlocks 2) + 1 failed review
sv() { jq -nc --argjson r "${RUN:-[]}" '{slots:4,running:$r,usage:{five:{pct:1,cap:80},week:{pct:1,cap:85}},
  queue:[{id:"#1 d",name:"n",meta:"S"}],
  blocked:[{id:"#1 g1",name:"G1",why:"gated (needs approval)"},{id:"#1 g2",name:"G2",why:"gated (needs approval)"},
    {id:"#1 f",name:"F",why:"failed review"},{id:"#1 x",name:"X",why:"waits on g2"},{id:"#1 y",name:"Y",why:"waits on g2"}]}' \
  | bash "$D/starved.sh" | paste -sd, -; }
chk "starved: 3 cands, unlocker first" "$(sv)" '#1 g2|G2|approve|unlocks 2,#1 g1|G1|approve|unlocks 0,#1 f|F|retry|unlocks 0'
R='[{"id":"t1","desc":"x"},{"id":"t2","desc":"x"},{"id":"t3","desc":"x"},{"id":"t4","desc":"x"}]'
chk "starved: 0 free -> empty" "$(RUN=$R sv)" ''
exit $fail
