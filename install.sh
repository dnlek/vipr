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

checkout_ref() {
  ref="${VIPR_REF:-}"
  [ -n "$ref" ] || ref="$(git -C "$VIPR_HOME" tag -l 'v*' --sort=-v:refname | head -n 1)"
  [ -n "$ref" ] || ref=main
  echo "vipr install: $ref"
  if git -C "$VIPR_HOME" show-ref --verify --quiet "refs/remotes/origin/$ref"; then
    git -C "$VIPR_HOME" checkout --quiet -B "$ref" "origin/$ref"
  else
    git -C "$VIPR_HOME" checkout --quiet "$ref"
  fi
}

if [ -d "$VIPR_HOME/.git" ]; then
  git -C "$VIPR_HOME" fetch --quiet --tags origin
else
  mkdir -p "$(dirname "$VIPR_HOME")"
  git clone "$VIPR_REPO" "$VIPR_HOME"
  git -C "$VIPR_HOME" fetch --quiet --tags origin
fi
checkout_ref

# editable: claude-workflow/ stays next to the package
uv tool install --force --editable "$VIPR_HOME"

case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "add ~/.local/bin to PATH to use 'vipr'";; esac
echo "next: vipr init"
