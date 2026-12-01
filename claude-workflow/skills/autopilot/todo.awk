# todo.awk: shared todo.md parsers (gawk). Use: awk -f todo.awk -e '<prog>'. Functions only.
# step() fills SEEN[letter]; the caller resets it per item (delete SEEN) so needs() ranges expand over that item's letters.
# step(l): 1 for "   a. [ ] **n** (m)" or "- [ ] **a. n** (m)"; sets S_LET S_ST S_TX (**n** (m) ...)
function step(l,  m) {
  S_LET = S_ST = S_TX = ""
  if (match(l, /^[ \t]*([a-z][0-9]*)\. \[(.)\] (.*)$/, m)) { S_LET = m[1]; S_ST = m[2]; S_TX = m[3] }
  else if (match(l, /^[ \t]*- \[(.)\] \*\*([a-z][0-9]*)\. (.*)$/, m)) { S_ST = m[1]; S_LET = m[2]; S_TX = "**" m[3] }
  else return 0
  SEEN[S_LET] = 1
  return 1
}
# item(l): 1 for "N. [ ] **#N" or "## ... #N" headers; sets I_ID (#N)
function item(l,  m) {
  I_ID = ""
  if (match(l, /^[0-9]+[a-z]*\. \[.\] \*\*(#[0-9]+)/, m) || match(l, /^##+ [^#]*(#[0-9]+)/, m)) { I_ID = m[1]; return 1 }
  return 0
}
# needs(meta): space-joined letters from "needs <list>"; else "" and N_FREE = free text
function needs(meta,  t, n, a, i, k, out, ks, nk, r, ok, lo, hi, j) {
  N_FREE = ""
  if (!match(meta, /needs [^;)]*/)) return ""
  t = substr(meta, RSTART + 6, RLENGTH - 6); sub(/[ \t]+$/, "", t)
  gsub(/,| and /, " ", t)
  n = split(t, a, /[ \t]+/); ok = (t ~ /[^ \t]/)
  for (i = 1; i <= n; i++) if (a[i] != "" && a[i] !~ /^[a-z][0-9]*((–|-)[a-z][0-9]*)?$/) ok = 0
  if (!ok) { N_FREE = t; sub(/^[ \t]+/, "", N_FREE); gsub(/ +/, " ", N_FREE); return "" }
  nk = 0; for (k in SEEN) ks[++nk] = k
  nk = asort(ks)
  for (i = 1; i <= n; i++) {
    if (a[i] == "") continue
    if (match(a[i], /(–|-)/)) {
      lo = substr(a[i], 1, RSTART - 1); hi = substr(a[i], RSTART + RLENGTH)
      for (j = 1; j <= nk; j++) if (ks[j] >= lo && ks[j] <= hi) out = out (out == "" ? "" : " ") ks[j]
    } else out = out (out == "" ? "" : " ") a[i]
  }
  return out
}
# precond(tx): short snippet if the approval clause or N_FREE signals a precondition, unless already met
function precond(tx,  c, re) {
  re = "top[- ]?ups?|tops up|precondition|first, stop if|stop if (lower|less|below|not)|only (after|once|when)|requires? "
  if (tx ~ /precondition met 20/) return ""
  c = ""
  if (match(tx, /approved [^:;)]*: [^;)]*/)) c = substr(tx, RSTART, RLENGTH)
  if (c ~ re) return substr(c, 1, 40)
  if (N_FREE ~ re) return substr(N_FREE, 1, 40)
  return ""
}
