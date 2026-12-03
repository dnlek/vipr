#!/usr/bin/env bash
# stack.sh against a temp git repo
set -eu
H="$(cd "$(dirname "$0")/.." && pwd)"
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT; cd "$D"
git init -q; git config user.email t@t; git config user.name t
echo 'echo' > a.sh; git add -A; git commit -qm init
[ "$(bash "$H/stack.sh")" = shell ]
echo '{}' > package.json; : > pyproject.toml; echo 'echo' > x.sh; git add -A
[ "$(bash "$H/stack.sh" | tr '\n' ' ')" = "node uv shell " ]
echo ok
