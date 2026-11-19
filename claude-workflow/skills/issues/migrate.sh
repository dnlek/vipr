#!/usr/bin/env bash
# Map todo.md `#id` items to GitHub issues.
#   migrate.sh [todo.md]            dry run: list items, flag collisions with existing issues/PRs (writes nothing)
#   migrate.sh --rewrite [--apply]  renumber old ids to issue numbers in todo.md + .autopilot/ (dry run unless --apply; once only)
#   migrate.sh --create [todo.md]   create one issue per open item (label `todo`, marker body, title only) and record
#                                   old→new in .autopilot/idmap.json. Re-runnable: items already mapped are skipped. Asks first (--yes skips).
set -u
create=0 yes=0 rw=0 apply=0 f=todo.md
for a in "$@"; do case $a in --create) create=1;; --yes) yes=1;; --rewrite) rw=1;; --apply) apply=1;; *) f=$a;; esac; done
[ -f "$f" ] || { echo "no $f" >&2; exit 1; }

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
if [ $rw = 1 ]; then
  map=.autopilot/idmap.json; [ -s $map ] || { echo "no $map: run --create first" >&2; exit 1; }
  [ -e .autopilot/idmap.rewritten ] && { echo "already rewritten ($(cat .autopilot/idmap.rewritten)); a second pass would renumber twice" >&2; exit 1; }
  files=("$f"); for g in .autopilot/{outcomes.jsonl,state.json,rejected.md,learned.md,log.md} .autopilot/gates/*.md; do [ -f "$g" ] && files+=("$g"); done
  # one pass over the whole map (no chained #1→#2→#3). `PR #57` / `issue #57` are real GitHub numbers, left alone.
  rw_perl='use JSON::PP; local $/; open F,"<",$ENV{MAP}; our %m=%{decode_json(<F>)}; close F; our ($ch,$sk)=(0,0);
    while(<STDIN>){ s/((?:PRs?|[Pp]ull(?: request)?s?|[Ii]ssues?)\s+)?#(\d+)\b/ $1 ? do{$sk++;$&} : exists $m{$2} ? do{$ch++;"#$m{$2}"} : $& /ge; print } print STDERR "$ch $sk\n"; '
  tot=0
  for g in "${files[@]}"; do
    out=$(MAP=$map perl -e "$rw_perl" < "$g" 2>"$tmp/cnt" >"$tmp/new"); read -r ch sk < "$tmp/cnt"
    [ "$ch" -gt 0 ] || [ "$sk" -gt 0 ] && printf '%-34s %4s renumbered, %s left (PR/issue refs)\n' "$g" "$ch" "$sk"
    tot=$((tot+ch)); [ $apply = 1 ] && [ "$ch" -gt 0 ] && cp "$tmp/new" "$g"
  done
  for g in .autopilot/gates/*.md; do [ -f "$g" ] || continue; b=$(basename "$g" .md); o=${b%-*}; nn=$(jq -r --arg i "$o" '.[$i] // empty' $map)
    [ -n "$nn" ] && { echo "rename $g → ${nn}-${b##*-}.md"; [ $apply = 1 ] && mv "$g" ".autopilot/gates/${nn}-${b##*-}.md"; }; done
  echo "total: $tot ids renumbered"
  if [ $apply = 1 ]; then
    cp $map todo-idmap.json
    N="> Ids up to $(date +%F) are renumbered to GitHub issue numbers (open items only). Older references (CHANGELOG, comments, docs) use the old ids: see todo-idmap.json (old → issue)." perl -0pi -e 's/\n/\n\n$ENV{N}\n\n/' "$f"
    date +%F > .autopilot/idmap.rewritten; echo "applied. committed copy of the map: todo-idmap.json"
  else echo "dry run: add --apply to write (backup is git; commit first)"; fi
  exit 0
fi
used=$tmp/used; items=$tmp/items
if gh_json=$( { gh issue list --state all --limit 1000 --json number,title,state; gh pr list --state all --limit 1000 --json number,title,state; } 2>/dev/null ); then
  printf '%s' "$gh_json" | jq -r '.[] | "\(.number)\t\(.state)\t\(.title)"' > "$used"; gh=1
else : > "$used"; gh=0; fi
echo "github: $([ $gh = 1 ] && echo "$(wc -l < "$used") issues+PRs in use" || echo 'unavailable (gh auth/repo?), collisions not checked')"
awk '
  # item header = numbered line whose bold starts with the id: `3. [ ] **#12 — title**` / `**#18 / #4 — ..**`; other #N mentions are references
  function flush() { if (id=="") return
    if (!(id in seen)) { seen[id]=1; order[++n]=id; ttl[id]=title; als[id]=alias } else dup[id]++
    if (open||own ~ /[ ~]/) op[id]=1; id="" }
  /^[ \t]{0,3}([0-9a-z]+\.|-) \[.\] \*\*#[0-9]+/ {
    flush(); h=$0; sub(/^[^*]*\*\*/,"",h); match(h,/^#[0-9]+/); id=substr(h,2,RLENGTH-1); open=0
    own=$0; match(own,/\[.\]/); own=substr(own,RSTART+1,1)
    alias=""; m=h; sub(/ [—–-] .*/,"",m); m=substr(m,RLENGTH+1)
    while (match(m,/#[0-9]+/)) { alias=alias " " substr(m,RSTART+1,RLENGTH-1); m=substr(m,RSTART+RLENGTH) }
    t=h; sub(/^[^—–]*[—–] */,"",t); sub(/\*\*.*/,"",t); title=t; next }
  id!="" && /^[ \t]*([a-z0-9]+\.|-) \[[ ~]\]/ { open=1 }
  END { flush(); for (i=1;i<=n;i++) { k=order[i]; print k "\t" (k in op ? "open" : "done") "\t" ttl[k] "\t" als[k] "\t" dup[k]+0 } }
' "$f" > "$items"
is_used() { awk -F'\t' -v n="$1" '$1==n{print $2 ": " $3; f=1; exit} END{exit !f}' "$used"; }
printf '%-6s %-5s %-9s %s\n' id state github title
while IFS=$'\t' read -r id st title als dup; do
  hit=$([ $gh = 1 ] && is_used "$id"); : "${hit:=}"
  printf '%-6s %-5s %-9s %s\n' "#$id" "$st" "${hit:+COLLIDES}" "${title:0:70}${als:+  (also${als// / #})}"; [ -n "$hit" ] && printf '         ↳ %s\n' "$hit"
done < "$items"
no=$(grep -c $'\topen\t' "$items"); n=$(wc -l < "$items")
col=$(while IFS=$'\t' read -r id st _; do [ $gh = 1 ] && is_used "$id" >/dev/null && echo "$st"; done < "$items")
dups=$(awk -F'\t' '$5>0{printf "#%s(x%d) ", $1, $5+1}' "$items"); [ -n "$dups" ] && echo "DUPLICATE ids (headers sharing one id; fix in todo.md before --create): $dups"
echo "---"; echo "items: $n (open $no, done $((n-no)))"; echo "issues to create: $no (done items get no issue)"
[ $gh = 1 ] && echo "collisions: open $(grep -c open <<<"$col"), done $(grep -c done <<<"$col") (done = bare #id would link to an unrelated issue/PR)"
[ $create = 1 ] || exit 0

# ---- create ----
[ $gh = 1 ] || { echo "gh unavailable; cannot create" >&2; exit 1; }
mkdir -p .autopilot; map=.autopilot/idmap.json; [ -s $map ] || echo '{}' > $map
repo=$(gh repo view --json nameWithOwner -q .nameWithOwner) || exit 1
gh label create todo --color 0e8a16 --description "tracked in todo.md; the daemon ignores it" --force >/dev/null || exit 1
# recover from a crash between create and map write: rebuild from marker bodies
# shortcut: recovery maps only the primary id from the marker, not header aliases (`#18 / #4`); add aliases to the marker if a crash recovery ever matters
gh issue list --label todo --state all --limit 1000 --json number,body \
  | jq -c '.[] | {n:.number, id:((.body // "") | capture("<!-- todo:#(?<id>[0-9]+) -->").id?)} | select(.id)' \
  | while read -r r; do jq --argjson r "$r" '. + {($r.id): $r.n}' $map > $tmp/m && mv $tmp/m $map; done
todo=$(while IFS=$'\t' read -r id st _; do [ "$st" = open ] && [ "$(jq -r --arg i "$id" '.[$i] // empty' $map)" = "" ] && echo "$id"; done < "$items" | wc -l)
echo "will create $todo issues in $repo (label: todo); $((no-todo)) already mapped"
[ "$todo" -gt 0 ] || { echo "nothing to create"; exit 0; }
if [ $yes = 0 ]; then read -r -p "create $todo public issues in $repo? [y/N] " ans </dev/tty; [ "$ans" = y ] || { echo aborted; exit 1; }; fi
while IFS=$'\t' read -r id st title als; do
  [ "$st" = open ] || continue
  [ -z "$(jq -r --arg i "$id" '.[$i] // empty' $map)" ] || continue
  url=$(gh issue create --label todo --title "${title:0:240}" --body "<!-- todo:#$id -->
Tracked in todo.md as #$id (old id). Body is filled by the todo sync." ) || { echo "stopped at #$id: gh failed" >&2; exit 1; }
  new=${url##*/}
  jq --arg i "$id" --argjson n "$new" '. + {($i): $n}' $map > $tmp/m && mv $tmp/m $map
  for x in $als; do [ -n "$(awk -F'\t' -v n="$x" '$1==n' "$items")" ] || jq --arg i "$x" --argjson n "$new" '. + {($i): $n}' $map > $tmp/m && mv $tmp/m $map; done
  echo "#$id → #$new"; sleep 2   # stay under GitHub's content-creation rate limit
done < "$items"
echo "done: $(jq 'length' $map) ids in $map. Next: rewrite ids (not run)."
