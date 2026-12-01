#!/usr/bin/env bash
# Static sensor: autopilot mines its own logs. Prints scout JSON array. Missing files skipped.
A=.autopilot
norm() { sed -E 's/[0-9]+([:.-][0-9]+)*Z?//g; s/[[:space:]]+/ /g; s/^ | $//g'; }
emit() { # emit <count> <where> <text> <fix>
  local fp; fp=self-$(printf %s "$3" | norm | md5sum | cut -c1-12)
  jq -cn --arg fp "$fp" --argjson n "$1" --arg w "$2" --arg e "$3" --arg f "$4" \
    '{fp:$fp,kind:"bug",tag:"safe",impact:3,effort:2,confidence:(if $n>=3 then 0.9 else 0.6 end),where:$w,evidence:("x\($n): "+$e)[0:120],fix:$f}'
}
{
  if [ -f $A/outcomes.jsonl ]; then
    jq -r 'select(.result=="blocked")|.reason//empty' $A/outcomes.jsonl 2>/dev/null | norm | sort | uniq -c |
    while read -r n r; do [ "$n" -ge 2 ] && emit "$n" $A/outcomes.jsonl "blocked: $r" "Fix root cause of recurring block: $r"; done
  fi
  if [ -f $A/log.md ]; then
    tail -50 $A/log.md | grep -oiE 'NOT run|denied|uncommitted|left unlaunched' | tr A-Z a-z | sort | uniq -c |
    while read -r n r; do [ "$n" -ge 3 ] && emit "$n" $A/log.md "log repeats '$r'" "Investigate why autopilot ticks keep logging '$r'"; done
    grep -oE 'picked=#[0-9]+ ?[a-z]?\b' $A/log.md | sed 's/picked=//; s/ //g' | sort | uniq -c |
    while read -r n s; do
      [ "$n" -ge 3 ] || continue
      grep -q "\"id\":\"$(sed -E 's/^(#[0-9]+)([a-z])$/\1 ?\2/' <<<"$s")\".*\"result\":\"shipped\"" $A/outcomes.jsonl 2>/dev/null && continue
      emit "$n" $A/log.md "step $s picked on $n ticks without [x]" "Find why step $s keeps being picked but never completes"
    done
  fi
  if [ -s $A/why-idle ] && [ -n "$(find $A/why-idle -mmin +60 2>/dev/null)" ]; then
    emit 1 $A/why-idle "why-idle stale >1h: $(head -c 80 $A/why-idle)" "Check whether the loop is stuck; why-idle should clear when work resumes"
  fi
  for f in hubline.err runner.log; do
    [ -f $A/$f ] || continue
    m=$(grep -iE 'error|Traceback|command not found' $A/$f | tail -50 | norm | sort | uniq -c | sort -rn | head -3)
    [ -n "$m" ] && while read -r n r; do emit "$n" "$A/$f" "$f: $r" "Fix the error reported in $f: $r"; done <<<"$m"
  done
} | jq -s '.[0:5]'
