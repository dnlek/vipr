#!/usr/bin/env bash
# Symlink these skills/agents into ~/.claude and put `autopilot` on PATH. Re-runnable. Existing real files are moved to *.bak.
set -eu
here=$(cd "$(dirname "$0")" && pwd); dest=${CLAUDE_HOME:-$HOME/.claude}
mkdir -p "$dest/skills" "$dest/agents" "$HOME/.local/bin"
link() { # src dst
  if [ -e "$2" ] && [ ! -L "$2" ]; then mv "$2" "$2.bak"; echo "  backed up $2 -> $2.bak"; fi
  ln -sfn "$1" "$2"; echo "  $2 -> $1"
}
for s in "$here"/skills/*/; do link "${s%/}" "$dest/skills/$(basename "$s")"; done
for a in "$here"/agents/*.md; do link "$a" "$dest/agents/$(basename "$a")"; done
# agy (Antigravity CLI): link the subagent-free skills into its skills dir; no agy -> nothing
if command -v agy >/dev/null 2>&1; then
  agy_dest=${AGENTS_HOME:-$HOME/.agents}/skills; mkdir -p "$agy_dest"
  for s in todo next commit debt skip what-next tasks; do link "$here/skills/$s" "$agy_dest/$s"; done
fi
# `autopilot` = `vipr pilot` (the old bash driver is gone); replace an old symlink with a wrapper
rm -f "$HOME/.local/bin/autopilot"
printf '#!/usr/bin/env bash\nexec vipr pilot "$@"\n' > "$HOME/.local/bin/autopilot"
chmod +x "$HOME/.local/bin/autopilot"; echo "  $HOME/.local/bin/autopilot -> vipr pilot"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "add ~/.local/bin to PATH to use 'autopilot'";; esac
echo "done. Requires: claude, jq, git, awk, vipr. Run: autopilot [project-dir]"
