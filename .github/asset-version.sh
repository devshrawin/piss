#!/usr/bin/env bash
# GitHub Pages lets browsers keep scripts for ten minutes, while data.json is always fetched fresh. Every
# script and stylesheet address therefore carries ?v=<hash of their contents>, so new pages never run old code.
#   .github/asset-version.sh          update the addresses after editing docs/*.js or docs/*.css
#   .github/asset-version.sh --check  fail if they are out of date (run by CI)
set -euo pipefail
cd "$(dirname "$0")/../docs"

strip() { sed -E 's/\?v=[0-9a-f]+//g' "$@"; }
version=$(for f in *.js *.css; do strip "$f"; done | sha256sum | cut -c1-8)

stale=0
for f in *.html *.js; do
  new=$(strip "$f" | sed -E \
    -e "s#(from '\./[a-z-]+\.js)'#\1?v=$version'#g" \
    -e "s#((src|href)=\"(/piss/)?[a-z-]+\.(js|css))\"#\1?v=$version\"#g")
  if [[ "$new" != "$(cat "$f")" ]]; then
    if [[ "${1:-}" == "--check" ]]; then echo "docs/$f has an out-of-date asset version"; stale=1
    else printf '%s\n' "$new" > "$f"; fi
  fi
done
if ((stale)); then echo "Run .github/asset-version.sh and commit the result."; exit 1; fi
