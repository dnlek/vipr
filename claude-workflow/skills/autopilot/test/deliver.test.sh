#!/usr/bin/env bash
# deliver.sh: two steps -> two message groups with files, no commit; code findings -> no packet
real=$(dirname "$(readlink -f "$0")")/..
d=$(mktemp -d); cd "$d" || exit 1
mkdir -p sd/sensors bin
cp "$real/deliver.sh" sd/
printf '#!/usr/bin/env bash\necho "[]"\n' > sd/sensors/code.sh
printf '#!/usr/bin/env bash\nprintf "feat(x): did it (#9 a)\\n- one line\\n"\n' > bin/claude; chmod +x bin/claude
git init -q . && git config user.email t@t && git config user.name t
cat > todo.md <<'EOF'
1. [x] **#9 — Thing** (S)
   a. [x] **First** (S): do. Files: `one.txt`, `dir/two.txt` (new). Reuse: `zzz.txt`.
   b. [x] **Second** (S): do. Files: `three.txt`. Not: x.
EOF
echo "- #9 a: first" > CHANGELOG.md
git add . && git commit -qm init
head=$(git rev-parse HEAD)
mkdir dir; echo 1 > one.txt; echo 2 > dir/two.txt; echo 3 > three.txt
f=0; ok() { [ "$1" = 0 ] || { echo "FAIL $2"; f=1; }; }
export PATH="$d/bin:$PATH"

bash sd/deliver.sh 9 >/dev/null; ok $? "exit"
g=.autopilot/gates/deliver-9.md
[ "$(grep -c '^message:' "$g")" = 2 ]; ok $? "two message groups"
grep -q '^kind: commit' "$g" && grep -q '^step: #9' "$g" && grep -q '^ask: Commit #9?' "$g" && grep -q '^approve-token: approved ' "$g"; ok $? "header"
grep -q -- '- one.txt' "$g" && grep -q -- '- dir/two.txt' "$g" && grep -q -- '- three.txt' "$g"; ok $? "files"
grep -q 'zzz.txt' "$g"; [ $? != 0 ]; ok $? "unchanged file excluded"
[ "$(git rev-parse HEAD)" = "$head" ]; ok $? "no commit made"

rm -rf .autopilot
printf '#!/usr/bin/env bash\necho "[{\\"fp\\":\\"a\\"},{\\"fp\\":\\"b\\"}]"\n' > sd/sensors/code.sh
o=$(bash sd/deliver.sh 9)
[ "$o" = "deliver blocked: 2 findings" ]; ok $? "blocked message: $o"
[ ! -e "$g" ]; ok $? "no packet on findings"

[ "$f" = 0 ] && echo "deliver.test.sh ok"
exit "$f"
