# Sourced helper shared by lanes.sh and hubline.sh. paint <r|g|y|d|n> <text>: colour when COLOR=1.
paint() {
  if [ "${COLOR:-0}" = 1 ]; then
    case $1 in r) printf '\033[31m%s\033[0m\n' "$2";; g) printf '\033[32m%s\033[0m\n' "$2";;
      y) printf '\033[33m%s\033[0m\n' "$2";; d) printf '\033[2m%s\033[0m\n' "$2";; *) printf '%s\n' "$2";; esac
  else printf '%s\n' "$2"; fi
}
