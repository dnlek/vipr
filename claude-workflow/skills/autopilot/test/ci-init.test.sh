#!/usr/bin/env bash
# ci-init.sh: generates .github/workflows/test.yml from detected stacks
S=$(dirname "$(readlink -f "$0")")/../ci-init.sh; f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
has() { grep -q -- "$3" "$2" || { echo "FAIL $1: missing '$3'"; f=1; }; }
mk() { D=$(mktemp -d); cd "$D" || exit 1; git init -q; }
parse() { if python3 -c 'import yaml' 2>/dev/null; then python3 -c 'import yaml,sys;yaml.safe_load(open(sys.argv[1]))' "$1" && echo ok; else grep -q 'runs-on' "$1" && echo ok; fi; }
Y=.github/workflows/test.yml

mk; echo '{}' > package.json; echo '{}' > tsconfig.json; echo 18 > .nvmrc
bash "$S" >/dev/null; chk "node rc" $? 0
has node $Y 'npm ci'; has node $Y 'npm test --if-present'; has node $Y 'npm run lint --if-present'
has node $Y 'node-version-file: .nvmrc'; has node $Y 'tsc --noEmit'
chk "node parses" "$(parse $Y)" ok
chk "node no uv" "$(grep -c setup-uv $Y)" 0
bash "$S" >/dev/null 2>&1; chk "refused" $? 1
echo MARK >> $Y; bash "$S" >/dev/null 2>&1; chk "still refused" "$(grep -c MARK $Y)" 1
bash "$S" --force >/dev/null; chk "force" "$(grep -c MARK $Y)" 0

mk; echo '[project]' > pyproject.toml
bash "$S" >/dev/null
has uv $Y 'setup-uv@v5'; has uv $Y 'pytest'; has uv $Y 'uv sync'
chk "uv no node" "$(grep -c setup-node $Y)" 0

mk; echo '{}' > package.json; echo '[project]' > pyproject.toml
mkdir test; printf 'exit 0\n' > test/a.test.sh; git add test
bash "$S" >/dev/null
chk "jobs" "$(grep -c 'runs-on' $Y)" 3
has both $Y 'node-version: lts/\*'; has both $Y 'git ls-files'; has both $Y 'actions/checkout@v4'
has both $Y 'pull_request'
chk "both parses" "$(parse $Y)" ok
exit $f
