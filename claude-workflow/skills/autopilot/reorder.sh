#!/usr/bin/env bash
# Applies board edits (.autopilot/commands/edits.jsonl) to todo.md. No LLM. Run from project root.
# Appends one result line per op to .autopilot/edits-result.jsonl, truncates edits.jsonl,
# prints "N applied, M rejected". Ops: move (item or step), skip, retry, note.
A=.autopilot; E=$A/commands/edits.jsonl; R=$A/edits-result.jsonl
[ -s "$E" ] || { echo "0 applied, 0 rejected"; exit 0; }
[ -f todo.md ] || { echo "0 applied, 0 rejected"; exit 0; }
ap=0; rj=0
ITEM='^[0-9]+\. \[.\] \*\*#[0-9]+([^0-9]|$)'

# awk program for moves. -v id,before,mode(item|step). Exit 2 + "ERR:<why>" on stderr when rejected.
MOVE='
function isitem(s) { return s ~ /^[0-9]+\. \[.\] \*\*#[0-9]+([^0-9]|$)/ }
function key(s,  m) { if (mode=="item") { match(s,/#[0-9]+/); return substr(s,RSTART,RLENGTH) } match(s,/[a-z]\./); return substr(s,RSTART,1) }
function isstep(s) { return s ~ /^[ \t]*[a-z]\. \[.\] / }
function die(w) { print "ERR:" w > "/dev/stderr"; exit 2 }
{ L[++n]=$0 }
END {
  lo=1; hi=n
  if (mode=="step") {
    for (i=1;i<=n;i++) if (isitem(L[i]) && key2(L[i])==num) { lo=i+1; break }
    if (lo==1) die("id not found")
    for (hi=lo; hi<=n && !isitem(L[hi]) && L[hi] !~ /^## /; hi++) ; hi--
  }
  nb=0
  for (i=lo;i<=hi;i++) if ((mode=="item") ? isitem(L[i]) : isstep(L[i])) { s[++nb]=i; k[nb]=key(L[i]) }
  for (b=1;b<=nb;b++) {
    e=s[b]; while (e+1<=hi && !((mode=="item") ? (isitem(L[e+1]) || L[e+1] ~ /^## /) : isstep(L[e+1]))) e++
    be=e; while (be>s[b] && L[be] !~ /[^ \t]/) be--
    en[b]=be; tb[b]=e-be; ee[b]=e
  }
  for (b=1;b<=nb;b++) { if (k[b]==id) a=b; if (k[b]==before) t=b }
  if (!a) die("id not found")
  if (before=="") { m=0; for (b=1;b<=nb;b++) if (b!=a) p[++m]=b; p[++m]=a }
  else {
    if (!t) die(stale ? "stale base: before target gone" : "before not found")
    m=0; for (b=1;b<=nb;b++) { if (b==a) continue; if (b==t) p[++m]=a; p[++m]=b }
    if (a==t) { m=0; for (b=1;b<=nb;b++) p[++m]=b }
  }
  for (b=1;b<=nb;b++) pos[s[b]]=b
  c=0
  for (i=1;i<=n;i++) {
    if (i in pos) {
      b=pos[i]; q=p[b]
      for (j=s[q];j<=en[q];j++) { l=L[j]; if (mode=="item" && j==s[q]) sub(/^[0-9]+/, ++c, l); print l }
      for (j=0;j<tb[b];j++) print ""
      i=ee[b]
    } else print L[i]
  }
}
function key2(s,  m) { match(s,/#[0-9]+/); return substr(s,RSTART+1,RLENGTH-1) }
'

# awk for skip/retry: -v letter,num,act. Edits the step line status.
STEP='
function isitem(s) { return s ~ /^[0-9]+\. \[.\] \*\*#[0-9]+([^0-9]|$)/ }
{ if (isitem($0)) { match($0,/#[0-9]+/); cur=substr($0,RSTART+1,RLENGTH-1) }
  else if (cur==num && !done && match($0,/^[ \t]*[a-z]\. \[.\] /)) {
    st=substr($0,RSTART+RLENGTH-3,1); lt=substr($0,RSTART+RLENGTH-7,1)
    if (lt==letter) {
      done=1; pre=substr($0,1,RSTART+RLENGTH-4); post=substr($0,RSTART+RLENGTH-2)
      if (act=="skip") $0=pre "-" post
      else { if (st!="~" && st!=" ") { print "ERR:step not retryable ([" st "])" > "/dev/stderr"; bad=1 }
             gsub(/ *; *failed review[^;)]*\)/,")",post); gsub(/ *\( *failed review[^;)]*\)/,"",post); gsub(/ *; *failed review/,"",post); sub(/ *failed review\.?$/,"",post); $0=pre " " post }
    } }
  print }
END { if (!done) { print "ERR:id not found" > "/dev/stderr"; exit 2 } if (bad) exit 2 }
'

# note: -v line. Appends under ## Inbox, creating it above ## Review (or at end).
NOTE='
{ L[++n]=$0 }
END {
  for (i=1;i<=n;i++) if (L[i]=="## Inbox") { ib=i; break }
  if (ib) {
    for (j=ib+1;j<=n && L[j] !~ /^## /;j++) ; j--
    while (j>ib && L[j] !~ /[^ \t]/) j--
    for (i=1;i<=n;i++) { print L[i]; if (i==j) print line }
    exit
  }
  for (i=1;i<=n;i++) if (L[i]=="## Review") { rv=i; break }
  if (!rv) rv=n+1
  for (i=1;i<rv;i++) print L[i]
  if (rv>1 && L[rv-1] ~ /[^ \t]/) print ""
  print "## Inbox"; print ""; print line; print ""
  for (i=rv;i<=n;i++) print L[i]
}
'

while IFS= read -r raw || [ -n "$raw" ]; do
  [ -n "${raw//[[:space:]]/}" ] || continue
  why=""
  if ! op=$(printf '%s' "$raw" | jq -c . 2>/dev/null); then op=$(jq -cn --arg r "$raw" '{raw:$r}'); why="invalid json"; fi
  if [ -z "$why" ]; then
    kind=$(jq -r '.op // ""' <<<"$op"); id=$(jq -r '.id // ""' <<<"$op")
    before=$(jq -r '.before // ""' <<<"$op"); base=$(jq -r '.base // ""' <<<"$op")
    tmp=$(mktemp "$PWD/.todo.XXXXXX")
    case "$kind" in
      move)
        stale=0
        if [ -n "$base" ] && [ "$base" != "$(sha1sum todo.md | cut -c1-12)" ]; then stale=1; fi
        if [[ $id =~ ^#([0-9]+)$ && ( -z $before || $before =~ ^#[0-9]+$ ) ]]; then
          mode=item; num=""
        elif [[ $id =~ ^#([0-9]+)([a-z])$ && ( -z $before || $before =~ ^#([0-9]+)([a-z])$ ) ]]; then
          n1=${id#\#}; n1=${n1%?}; n2=$n1; [ -n "$before" ] && { n2=${before#\#}; n2=${n2%?}; }
          if [ "$n1" != "$n2" ]; then why="cross-item step move"; fi
          mode=step; num=$n1; id=${id: -1}; before=${before: -1}
        else why="bad id/before"; fi
        if [ -z "$why" ]; then
          if [ "$mode" = item ]; then ids=$id; bf=$before; else ids=$id; bf=$before; fi
          err=$(awk -v mode=$mode -v id="$ids" -v before="$bf" -v num="$num" -v stale=$stale "$MOVE" todo.md 2>&1 >"$tmp") || why=${err#ERR:}
        fi ;;
      skip|retry)
        if [[ $id =~ ^#([0-9]+)([a-z])$ ]]; then
          err=$(awk -v num="${BASH_REMATCH[1]}" -v letter="${BASH_REMATCH[2]}" -v act="$kind" "$STEP" todo.md 2>&1 >"$tmp") || why=${err#ERR:}
        else why="bad id"; fi ;;
      note)
        txt=$(jq -r '.text // ""' <<<"$op")
        if [ -z "$txt" ]; then why="empty note"
        elif [ ${#txt} -gt 500 ]; then why="note too long"
        else
          txt=${txt//$'\n'/ }
          awk -v line="- $txt (board, $(date +%F))" "$NOTE" todo.md >"$tmp" || why="note failed"
        fi ;;
      *) why="unknown op" ;;
    esac
    if [ -z "$why" ]; then chmod --reference=todo.md "$tmp" 2>/dev/null; mv "$tmp" todo.md; else rm -f "$tmp"; fi
  fi
  if [ -z "$why" ]; then st=applied; ap=$((ap+1)); else st=rejected; rj=$((rj+1)); fi
  jq -c --arg s "$st" --arg w "$why" --arg ts "$(date -u +%FT%TZ)" '. + {status:$s, why:$w, ts:$ts}' <<<"$op" >>"$R"
done <"$E"
: >"$E"
echo "$ap applied, $rj rejected"
