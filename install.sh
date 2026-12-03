#!/bin/sh
# vipr installer: curl -LsSf https://raw.githubusercontent.com/dnlek/vipr/main/install.sh | sh
set -eu

VIPR_REPO="${VIPR_REPO:-https://github.com/dnlek/vipr}"
VIPR_HOME="${VIPR_HOME:-$HOME/.local/share/vipr}"

if ! command -v git >/dev/null 2>&1; then
  echo "vipr install: git is required but not found" >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$PATH"
  export PATH
fi

if [ -d "$VIPR_HOME/.git" ]; then
  git -C "$VIPR_HOME" pull --ff-only
else
  mkdir -p "$(dirname "$VIPR_HOME")"
  git clone "$VIPR_REPO" "$VIPR_HOME"
fi

# editable: claude-workflow/ stays next to the package
uv tool install --force --editable "$VIPR_HOME"

case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "add ~/.local/bin to PATH to use 'vipr'";; esac
echo "next: vipr init"
