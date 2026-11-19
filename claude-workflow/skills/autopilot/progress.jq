# stream-json lines in (raw), human progress lines out
def clip(n): gsub("\\s+";" ") | .[0:n];
def last_arg: [split(" ")[] | select(length>0 and (startswith("-")|not))] | last // "";
def seg: split("[;|&]+";null)[0] | sub("^\\s+";"");
def bash_say:
  (.description // "") as $d |
  if $d != "" then $d
  else (.command // "") as $c | ($c|seg) as $s |
    if   ($s|test("^(git )?(grep|rg)\\b")) then
      "Searching " + (($s|capture("(grep|rg)\\s+(-\\S+\\s+)*[\"'](?<p>[^\"']+)[\"']")|.p) // "text") + " in " + ($s|last_arg)
    elif ($s|test("^(sed -n|head|tail|cat)\\b")) then "Reading " + ($s|last_arg)
    elif ($s|test("^(npm test|npx vitest|npm run test)")) then "Running tests"
    elif ($s|test("^npx tsc")) then "Typechecking"
    elif ($s|test("^npm run ")) then "Running npm " + ($s|sub("^npm run (-s )?";"")|split(" ")[0])
    elif ($s|test("^git ")) then "git " + ($s|sub("^git ";"")|clip(50))
    elif ($s|test("^curl")) then "Fetching " + ($s|last_arg)
    else ($s|clip(70)) end
  end;
def say:
  if   .name=="Bash"  then .input|bash_say
  elif .name=="Read"  then "Reading " + (.input.file_path // "")
  elif .name=="Grep"  then "Searching " + (.input.pattern // "") + " in " + (.input.path // ".")
  elif .name=="Glob"  then "Finding files " + (.input.pattern // "")
  elif (.name=="Edit" or .name=="Write") then "Editing " + (.input.file_path // "")
  elif .name=="Agent" then "Agent " + (.input.subagent_type // "") + ": " + (.input.description // "")
  elif .name=="Skill" then "Running /" + (.input.skill // "")
  elif (.name|startswith("mcp__")) then (.name|split("__")|last|gsub("_";" "))
  else .name end;
fromjson? // empty | select(.type=="assistant") | .message.content[]? |
if .type=="text" then "▸ " + .text
elif .type=="tool_use" then "  · " + (say|clip(110))
else empty end
