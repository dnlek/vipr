#!/usr/bin/env bash
# Static ci sensor: failed remote runs on current branch + missing test workflow. stdout = scout JSON array only ([] = clean). Run in repo root.
out=$(mktemp); trap 'rm -f "$out"' EXIT
: > "$out"

if command -v gh >/dev/null 2>&1; then
  runs=$(gh run list --branch "$(git branch --show-current)" --limit 5 --json databaseId,conclusion,name,url,headSha 2>/dev/null </dev/null)
  while IFS=$'\t' read -r id name url; do
    [ -n "$id" ] || continue
    log=$(gh run view "$id" --log-failed 2>/dev/null </dev/null | tail -40)
    first=$(grep -m1 -iE 'error|fail' <<<"$log"); [ -n "$first" ] || first=$(grep -m1 . <<<"$log"); [ -n "$first" ] || first="run failed"
    slug=$(tr 'A-Z' 'a-z' <<<"$name" | tr -cs 'a-z0-9' '-' | sed 's/^-//;s/-$//')
    jq -nc --arg fp "ci-$slug-fail" --arg t "CI \"$name\" fails" --arg w "$url" --arg e "${first:0:120}" \
      '{fp:$fp,title:$t,kind:"bug",tag:"safe",impact:5,effort:2,confidence:0.9,where:$w,evidence:$e,fix:"Read the failed run log (gh run view --log-failed), fix the first error, push."}' >> "$out"
  done < <(jq -r '.[]? | select(.conclusion=="failure") | [.databaseId,.name,.url] | @tsv' <<<"$runs" 2>/dev/null)
fi

if ! grep -lE 'npm test|pytest|test\.sh' .github/workflows/* >/dev/null 2>&1; then
  jq -nc '{fp:"ci-no-test-workflow",title:"No CI workflow runs tests",kind:"bug",tag:"safe",impact:4,effort:2,confidence:0.9,where:".github/workflows",evidence:"no workflow matches npm test|pytest|test.sh",fix:"run `bash ~/.claude/skills/autopilot/ci-init.sh`"}' >> "$out"
fi
jq -sc 'unique_by(.fp)' "$out"
