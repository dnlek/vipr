#!/usr/bin/env bash
# Static code sensor: tests + lint per detected stack. stdout = scout JSON array only ([] = clean). Run in repo root.
stk=$(dirname "$(readlink -f "$0")")/../stack.sh
out=$(mktemp); trap 'rm -f "$out"' EXIT
: > "$out"

# run <cmd...>: on non-zero exit append one finding (JSON line) to $out
run() {
  local cmd="$*" o rc
  o=$("$@" 2>&1 </dev/null | tail -40; exit "${PIPESTATUS[0]}"); rc=$?
  [ "$rc" = 0 ] && return
  local first slug h where
  first=$(grep -m1 -iE 'error|fail|not ok|FAIL' <<<"$o"); [ -n "$first" ] || first=$(grep -m1 . <<<"$o"); [ -n "$first" ] || first="exit $rc"
  slug=$(tr -cs 'a-zA-Z0-9' '-' <<<"$cmd" | sed 's/^-//;s/-$//' | cut -c1-40)
  h=$(tr -d '0-9' <<<"$first" | md5sum | cut -c1-8)
  where=$(grep -m1 -oE '[A-Za-z0-9_./-]+\.[A-Za-z]+:[0-9]+' <<<"$o"); [ -n "$where" ] || where=$cmd
  jq -nc --arg fp "code-$slug-$h" --arg t "\`$cmd\` fails" --arg w "$where" --arg e "${first:0:120}" --arg c "$cmd" \
    '{fp:$fp,title:$t,kind:"bug",tag:"safe",impact:4,effort:2,confidence:0.9,where:$w,evidence:$e,fix:("Run `"+$c+"`, fix the first error, rerun until green.")}' >> "$out"
}

for s in $(bash "$stk"); do
  case $s in
    node)
      run npm test --if-present
      run npm run lint --if-present
      [ -f tsconfig.json ] && run npx tsc --noEmit ;;
    uv)
      run uv run pytest -q
      uv run ruff --version >/dev/null 2>&1 && run uv run ruff check . ;;
    shell)
      files=$(git ls-files '*.sh')
      while IFS= read -r f; do [ -n "$f" ] && run bash -n "$f"; done <<<"$files"
      while IFS= read -r f; do [ -n "$f" ] && run bash "$f"; done < <(grep -E '(^|/)test/[^/]*\.test\.sh$' <<<"$files") ;;
  esac
done
jq -sc '.' "$out"
