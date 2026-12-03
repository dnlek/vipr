#!/usr/bin/env bash
# Static deps sensor: audit + outdated per detected stack. stdout = scout JSON array only ([] = clean). Run in repo root.
stk=$(dirname "$(readlink -f "$0")")/../stack.sh
out=$(mktemp); trap 'rm -f "$out"' EXIT
: > "$out"

# audit <json of [{name,severity}]>: high/critical -> impact 4
audit() {
  jq -c '.[] | select(.severity=="high" or .severity=="critical") |
    {fp:("deps-"+.name+"-audit"),title:(.name+" has a "+.severity+" vulnerability"),kind:"security",tag:"safe",impact:4,effort:2,confidence:0.9,
     where:"dependencies",evidence:(.name+": "+.severity+" advisory"),fix:("Upgrade "+.name+" to a patched version, rerun the audit.")}' <<<"$1" >> "$out" 2>/dev/null
}

# outdated <json of [{name,current,latest}]>: same major -> safe, new major -> never_auto
outdated() {
  jq -c '.[] | select(.current!=null and .latest!=null and .current!=.latest) |
    ((.current|split(".")[0]) != (.latest|split(".")[0])) as $maj |
    {fp:("deps-"+.name+(if $maj then "-major" else "-outdated" end)),title:(.name+" "+.current+" -> "+.latest),kind:"deps",
     tag:(if $maj then "never_auto" else "safe" end),impact:2,effort:(if $maj then 3 else 1 end),confidence:0.9,
     where:"dependencies",evidence:(.name+" "+.current+" behind "+.latest),
     fix:(if $maj then "Major bump: review the changelog and migrate by hand." else "Bump "+.name+" to "+.latest+", run tests." end)}' <<<"$1" >> "$out" 2>/dev/null
}

for s in $(bash "$stk"); do
  case $s in
    node)
      j=$(npm audit --omit=dev --json 2>/dev/null </dev/null)
      audit "$(jq -c '[(.vulnerabilities // {}) | to_entries[] | {name:.key,severity:.value.severity}]' <<<"$j" 2>/dev/null || echo '[]')"
      j=$(npm outdated --json 2>/dev/null </dev/null)
      outdated "$(jq -c '[to_entries[] | {name:.key,current:.value.current,latest:.value.latest}]' <<<"$j" 2>/dev/null || echo '[]')" ;;
    uv)
      j=$(uvx pip-audit -f json 2>/dev/null </dev/null)
      a=$(jq -c '[(.dependencies // [])[] | select((.vulns|length)>0) | {name:.name,severity:"high"}]' <<<"$j" 2>/dev/null) && audit "$a"
      j=$(uv pip list --outdated --format json 2>/dev/null </dev/null)
      outdated "$(jq -c '[.[] | {name:.name,current:.version,latest:.latest_version}]' <<<"$j" 2>/dev/null || echo '[]')" ;;
  esac
done
jq -sc '.' "$out"
