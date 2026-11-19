# In-flight subagent tracker. Same stream-json parsing as agents.jq.
# After each event that starts/finishes an Agent, emits the full in-flight set
# as one compact line: [{"id":<tool_use_id>,"desc":"<type>: <desc ≤80>","since":<epoch int>}]
# Finishes for unknown ids are ignored (no output). Empty input -> no output.
#
# NOTE: emits tojson strings, so run with -r (raw) to get plain compact JSON lines.
# autopilot.sh usage (atomic write: temp file, then mv):
#   claude ... --output-format stream-json | jq -nR --unbuffered -r -f slots.jq |
#     while IFS= read -r l; do printf '%s\n' "$l" > .autopilot/slots.json.tmp &&
#       mv .autopilot/slots.json.tmp .autopilot/slots.json; done
# When the tick exits (trap EXIT) autopilot.sh must write `[]` to .autopilot/slots.json.
foreach (inputs | fromjson? | select(. != null)) as $e ({s: [], emit: false};
  .emit = false |
  if $e.type == "assistant" then
    reduce ($e.message.content[]? | select(type == "object" and .type == "tool_use" and .name == "Agent")) as $t (.;
      .s += [{id: $t.id,
              desc: (($t.input.subagent_type // "agent") + ": " + (($t.input.description // "") | gsub("\\s+"; " ") | .[0:80])),
              since: (now | floor)}]
      | .emit = true)
  elif $e.type == "user" then
    reduce ($e.message.content[]? | select(type == "object" and .type == "tool_result")) as $r (.;
      if any(.s[]; .id == $r.tool_use_id) then .s |= map(select(.id != $r.tool_use_id)) | .emit = true else . end)
  else . end;
  select(.emit) | .s | tojson)
