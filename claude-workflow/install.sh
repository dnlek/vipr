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
chmod +x "$here/skills/autopilot/autopilot.sh"
link "$here/skills/autopilot/autopilot.sh" "$HOME/.local/bin/autopilot"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "add ~/.local/bin to PATH to use 'autopilot'";; esac
echo "done. Requires: claude, jq, git, awk. Run: autopilot [project-dir]"
