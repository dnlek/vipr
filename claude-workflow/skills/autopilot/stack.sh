#!/usr/bin/env bash
# Prints detected stacks (node|uv|shell), one per line. Run in repo root.
[ -f package.json ] && echo node
[ -f pyproject.toml ] && echo uv
[ -n "$(git ls-files '*.sh' 2>/dev/null | head -1)" ] && echo shell
exit 0
