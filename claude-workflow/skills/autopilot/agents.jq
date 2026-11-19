# stream-json lines in (-nR), one line per subagent start/finish out
foreach (inputs | fromjson? | select(. != null)) as $e ({m: {}, out: []};
  .out = [] |
  if $e.type == "assistant" then
    reduce ($e.message.content[]? | select(type == "object" and .type == "tool_use" and .name == "Agent")) as $t (.;
      (($t.input.subagent_type // "agent") + ": " + (($t.input.description // "") | gsub("\\s+"; " ") | .[0:80])) as $d
      | .m[$t.id] = $d | .out += ["▶ " + $d])
  elif $e.type == "user" then
    reduce ($e.message.content[]? | select(type == "object" and .type == "tool_result")) as $r (.;
      if .m[$r.tool_use_id] then .out += [(if $r.is_error then "✗ " else "✓ " end) + .m[$r.tool_use_id]] | del(.m[$r.tool_use_id]) else . end)
  else . end;
  .out[])
