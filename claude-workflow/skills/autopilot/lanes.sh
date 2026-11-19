#!/usr/bin/env bash
# Terminal lanes renderer: state JSON on stdin -> phone-friendly text. No LLM, no network.
# Env: COLUMNS (default 40), FORCE_COLOR (colour when not a tty), LANES_NOW (epoch override, tests).
set -euo pipefail
W=${COLUMNS:-40}
NOW=${LANES_NOW:-$(date +%s)}
COLOR=0
{ [ -t 1 ] || [ -n "${FORCE_COLOR:-}" ]; } && COLOR=1

jq -r --argjson w "$W" --argjson now "$NOW" '
def age: ($now - .) as $s | if $s < 0 then "0s" elif $s < 60 then "\($s)s"
  elif $s < 3600 then "\($s/60|floor)m" else "\($s/3600|floor)h\($s%3600/60|floor)m" end;
def row($c; $t): [$c, $t];
def bar($l; $u): (([([($u.pct/10)|floor,0]|max),10]|min)) as $n
  | row(if $u.pct >= $u.cap then "r" else "g" end;
        $l+("█"*$n)+("░"*(10-$n))+" \($u.pct)% / cap \($u.cap)");
(.slots // 0) as $slots | (.running // []) as $run | (.queue // []) as $q
| [ row(if .stop then "r" else "n" end;
    (if .stop then "STOP · " else "" end)
    + (if .tick then "tick \(.tick.pid): \(.tick.last // "")" else "idle" end)) ]
+ [ range(1; $slots+1) as $n
    | if $n <= ($run|length) then $run[$n-1] as $r
        | row("g"; "slot \($n)  \($r.id) \($r.desc) \($r.since|age)")
      else row("d"; "slot \($n)  idle" + (if ($q|length)==0 then ": nothing independent ready" else "" end)) end ]
+ [ row("n"; "queue " + (if ($q|length)==0 then "-" else ($q|map(.id)|join(" → ")) end)) ]
+ [ (.blocked // [])[] | row("y"; "blocked \(.id) \(.why)") ]
+ [ row("n"; "review \(.review // 0) · gates \(.gates // 0) · questions \(.questions // 0)"
    + (if (.releases // [])|length > 0 then " · releases \(.releases|join(","))" else "" end)) ]
+ (if .usage.five then [bar("5h   "; .usage.five)] else [] end)
+ (if .usage.week then [bar("week "; .usage.week)] else [] end)
| .[] | .[1] as $t | "\(.[0])\t" + (if ($t|length) > $w then $t[0:($w-1)]+"…" else $t end)
' | while IFS=$'\t' read -r c t; do
  if [ "$COLOR" = 1 ]; then
    case $c in r) printf '\033[31m%s\033[0m\n' "$t";; g) printf '\033[32m%s\033[0m\n' "$t";;
      y) printf '\033[33m%s\033[0m\n' "$t";; d) printf '\033[2m%s\033[0m\n' "$t";; *) printf '%s\n' "$t";; esac
  else printf '%s\n' "$t"; fi
done
