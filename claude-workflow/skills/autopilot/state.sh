#!/usr/bin/env bash
# Prints pipeline state as one JSON line (no LLM). Run from project root.
# Ports tasks() awk + pct() from autopilot.sh.
A=.autopilot
pids=$(pgrep -f '[c]laude.* -p /(autopilot|merge|deploy)' | head -1)
last=$(tail -1 $A/live.log 2>/dev/null | cut -c1-120)
pct() { jq -r --arg k "$1" --argjson n "$(date +%s)" '(.[$k] // {}) | if (.resetsAt // 0) > $n then ((.utilization // 0)*1000|floor/10) else 0 end' $A/usage.json 2>/dev/null || echo 0; }
rec=""; q=0
if [ -f todo.md ]; then
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
rec=$(awk -v today="${STATE_TODAY:-$(date +%F)}" -f "$D/todo.awk" -e '
  function flush(  i,n,w,j,why,p,m,dep) {
    for (i=1;i<=ns;i++) {
      if (st[i]=="x") { printf "D\t%s %s\t%s\n", id, let[i], nm[i]; continue }
      if (st[i]=="-") continue
      why=""
      if (st[i]=="~") why="failed review"
      else {
        dep=needs(mf[i]); p=precond(tx[i])
        n=split(dep,w," ")
        for (j=1;j<=n;j++) if ((w[j] in done)==0 && w[j]!=let[i] && (w[j] in have)) { why="waits on " w[j]; break }
        if (why=="" && match(tx[i], /(on or after|not before|dated|due( on)?|after) (20[0-9][0-9]-[0-9][0-9]-[0-9][0-9])/, m) && m[3] > today) why="not before " m[3]
        if (why=="" && mf[i] ~ /(^|[^A-Za-z])inline([^A-Za-z]|$)/) why="inline (run /next)"
        if (why=="" && tx[i] ~ /human step|human-tier|owner posts|owner runs|by hand/) why="gated (human)"
        if (why=="" && p!="") why="gated (precondition: " p ")"
        if (why=="" && tx[i] ~ /needs user|[Aa]pproves|spends|OpenRouter|never_auto|(^|[^A-Za-z])([Pp]rod|R2|[Dd]eploy)([^A-Za-z]|$)/ && tx[i] !~ /approved 20/) why="gated (needs approval)"
        if (why=="" && N_FREE!="") why="gated (needs: " substr(N_FREE,1,40) ")"
      }
      if (why=="") printf "Q\t%s %s\t%s\t%s\n", id, let[i], nm[i], md[i]; else printf "B\t%s %s\t%s\t%s\n", id, let[i], nm[i], why
    }
    ns=0; delete done; delete have; delete SEEN
  }
  item($0) { flush(); id=I_ID; next }
  step($0) {
    ns++; let[ns]=S_LET; st[ns]=S_ST; t=S_TX; tx[ns]=t; nm[ns]=t; sub(/^\*\*/,"",nm[ns]); sub(/\*\*.*/,"",nm[ns])
    md[ns]="?"; mf[ns]=""; if (match(t,/\([^)]*\)/)) { m=substr(t,RSTART+1,RLENGTH-2); mf[ns]=m; md[ns]=m; sub(/;? *needs.*/,"",md[ns]) }
    have[let[ns]]=1; if (st[ns]=="x") done[let[ns]]=1
  }
  END { flush() }' todo.md)
q=$(awk '/^## Questions/{f=1;next}/^## /{f=0}f&&/[^ ]/' todo.md | wc -l)
rv=$(awk '/^## Review/{f=1;next}/^## /{f=0}f&&/^[-0-9*]+[.)]? *\[ \]/' todo.md 2>/dev/null | wc -l)
base=$(sha1sum todo.md | cut -c1-12)
fi
out=$(grep "\"ts\": *\"$(date -u +%F)" $A/outcomes.jsonl 2>/dev/null | jq -c '{id,result,score}' 2>/dev/null)
g=$(ls $A/gates/*.md 2>/dev/null | wc -l)
rel=$(for f in $A/commands/*.md; do [ -e "$f" ] && basename "$f" .md; done)
run='[]'; [ -s $A/slots.json ] && run=$(jq -c . $A/slots.json 2>/dev/null || echo '[]')
pk='[]'; [ -s $A/picked.json ] && pk=$(jq -c . $A/picked.json 2>/dev/null || echo '[]')
stop=false; [ -e $A/STOP ] && stop=true
et=""; [ -n "$pids" ] && et=$(ps -o etimes= -p "$pids" 2>/dev/null | tr -d ' ')
jq -nc --argjson run "$run" --argjson pk "$pk" --arg pid "$pids" --arg et "$et" --argjson now "${STATE_NOW:-$(date +%s)}" --arg last "$last" --arg rec "$rec" --arg rel "$rel" --arg base "${base:-}" --arg out "$out" \
  --argjson q "${q:-0}" --argjson rv "${rv:-0}" --argjson g "$g" --argjson stop $stop \
  --argjson u5 "$(pct five_hour)" --argjson u7 "$(pct seven_day)" \
  --argjson c5 "${FIVE_CAP:-80}" --argjson c7 "${WEEK_CAP:-85}" \
  --arg log "$(tail -5 $A/log.md 2>/dev/null)" '
  def cl: gsub("\\s*\\(approved[^)]*\\)";"") | sub("^\\(S;[^)]*\\)\\s*";"");
  (if $pid=="" then [] else $pk end) as $pk |
  ($rec|split("\n")|map(select(length>0)|split("\t"))) as $r |
  {slots:4, running:$run, base:$base,
   done:(([$r[]|select(.[0]=="D")|{id:.[1],name:.[2]}]|.[-20:]) + ($out|split("\n")|map(select(length>0)|fromjson))),
   tick:(if $pid=="" then null else {pid:($pid|tonumber), last:$last, since:(if $et=="" then null else $now - ($et|tonumber) end)} end),
   picked:$pk,
   queue:[$r[]|select(.[0]=="Q" and ([.[1]]|inside($pk|map(.id))|not))|{id:.[1],name:(.[2]|cl),meta:.[3]}],
   blocked:[$r[]|select(.[0]=="B")|{id:.[1],name:(.[2]|cl),why:.[3]}],
   review:$rv, gates:$g, questions:$q, releases:($rel|split("\n")|map(select(length>0))),
   stop:$stop, usage:{five:{pct:$u5,cap:$c5},week:{pct:$u7,cap:$c7}},
   log:($log|split("\n")|map(select(length>0)))}'
