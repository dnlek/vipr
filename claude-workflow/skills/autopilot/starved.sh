#!/usr/bin/env bash
# Starved detector: free slots left after running+picked while steps are blocked -> prints
# up to `free` candidates, one per line: <id>|<name>|<approve|unblock|retry>|<unlocks N>
# Rank: most unlocks first, then gated/needs-user before failed review. State JSON on stdin (else state.sh).
# shortcut: unlocks = blocked steps in the same #N whose why is "waits on <letter>"; upgrade for cross-task deps.
D="$(cd "$(dirname "$0")" && pwd)"
if [ -t 0 ]; then s=$(bash "$D/state.sh"); else s=$(cat); fi
picked=$(bash "$D/sched.sh" <<<"$s" | grep -c .)
jq -r --argjson p "$picked" '
  (.slots-(.running|length)-$p) as $free | .blocked as $b |
  if $free<=0 then empty else
  [$b[] | select(.why|(startswith("waits on") or startswith("not before") or startswith("inline"))|not)
   | (.id|split(" ")) as $k
   | {id,name,kind:(if .why=="failed review" then "retry" elif (.why|startswith("gated")) then "approve" else "unblock" end),
      n:([$b[]|select((.id|split(" ")[0])==$k[0] and .why=="waits on "+$k[1])]|length)}]
  | sort_by([-.n,(if .kind=="retry" then 1 else 0 end)]) | .[:$free][]
  | "\(.id)|\(.name)|\(.kind)|unlocks \(.n)" end' <<<"$s"
