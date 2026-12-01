#!/usr/bin/env bash
# ci sensor: failed runs + missing test workflow, gh stubbed on PATH. Temp repos only.
s=$(dirname "$(readlink -f "$0")")/../sensors/ci.sh
f=0
chk() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2' want '$3'"; f=1; }; }
bin=$(mktemp -d)
cat > "$bin/gh" <<'EOF'
#!/usr/bin/env bash
case "$2" in
  list) cat "$GH_RUNS" ;;
  view) printf 'step\nTypeError: boom at x.js:3\nmore\n' ;;
esac
EOF
chmod +x "$bin/gh"
mk() { d=$(mktemp -d); cd "$d" || exit 1; git init -q -b main .; mkdir -p .github/workflows; }
export GH_RUNS=$bin/runs

mk; printf 'name: x\non: push\njobs: {}\n' > .github/workflows/pr-review-status.yml
echo '[]' > "$GH_RUNS"
o=$(PATH=$bin:$PATH bash "$s" 2>/dev/null)
chk "no-test count" "$(jq length <<<"$o")" 1
chk "no-test fields" "$(jq -r '.[0]|[.fp,.impact]|join(",")' <<<"$o")" "ci-no-test-workflow,4"
chk "no-test fix" "$(jq -r '.[0].fix|contains("ci-init.sh")' <<<"$o")" true

mk; printf 'run: npm test\n' > .github/workflows/ci.yml
echo '[{"databaseId":7,"conclusion":"failure","name":"Build & Test","url":"https://gh/run/7","headSha":"abc"},{"databaseId":6,"conclusion":"success","name":"Lint","url":"u6","headSha":"a"}]' > "$GH_RUNS"
o=$(PATH=$bin:$PATH bash "$s" 2>/dev/null)
chk "fail count" "$(jq length <<<"$o")" 1
chk "fail fields" "$(jq -r '.[0]|[.fp,.impact,.where]|join(",")' <<<"$o")" "ci-build-test-fail,5,https://gh/run/7"
chk "fail evidence" "$(jq -r '.[0].evidence|contains("TypeError")' <<<"$o")" true

mk; printf 'run: bash test.sh\n' > .github/workflows/ci.yml
echo '[{"databaseId":7,"conclusion":"success","name":"CI","url":"u","headSha":"a"}]' > "$GH_RUNS"
chk "green" "$(PATH=$bin:$PATH bash "$s" 2>/dev/null)" "[]"

mk; rm -rf .github
chk "no dir" "$(PATH=$bin:$PATH bash "$s" 2>/dev/null | jq -r '.[0].fp')" ci-no-test-workflow

# gh missing: skip run part, still clean
mk; printf 'run: pytest\n' > .github/workflows/ci.yml
chk "no gh" "$(PATH=/usr/bin:/bin bash "$s" 2>/dev/null)" "[]"

rm -rf "$bin"
[ $f = 0 ] && echo ok
exit $f
