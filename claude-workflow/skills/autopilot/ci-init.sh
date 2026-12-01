#!/usr/bin/env bash
# ci-init.sh [--force]: write .github/workflows/test.yml from stack.sh. Run in repo root.
D=$(dirname "$(readlink -f "$0")"); Y=.github/workflows/test.yml
if [ -e "$Y" ] && [ "$1" != "--force" ]; then echo "$Y exists; use --force to overwrite" >&2; exit 1; fi
st=$(bash "$D/stack.sh"); [ -n "$st" ] || { echo "no stack detected (node/uv/shell); nothing written" >&2; exit 1; }
mkdir -p .github/workflows
{
  printf 'name: test\non: [push, pull_request]\njobs:\n'
  for s in $st; do
    printf '  %s:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n' "$s"
    case $s in
    node)
      if [ -f .nvmrc ]; then v='node-version-file: .nvmrc'; else v='node-version: lts/*'; fi
      printf "      - uses: actions/setup-node@v4\n        with:\n          %s\n" "$v"
      printf '      - run: npm ci\n      - run: npm run lint --if-present\n      - run: npm test --if-present\n'
      [ -f tsconfig.json ] && printf '      - run: npx tsc --noEmit\n' ;;
    uv)
      printf '      - uses: astral-sh/setup-uv@v5\n      - run: uv sync\n      - run: uv run pytest -q\n' ;;
    shell)
      printf '      - run: |\n          f=0\n'
      printf '          for t in $(git ls-files '"'"'test/*.test.sh'"'"' '"'"'*/test/*.test.sh'"'"'); do bash "$t" || f=1; done\n'
      printf '          exit $f\n' ;;
    esac
  done
} > "$Y"
