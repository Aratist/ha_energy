#!/usr/bin/env bash
# Publie la version de manifest.json : tag vX.Y.Z + release GitHub (notes = section du CHANGELOG).
# Usage : scripts/release.sh [commit]   (HEAD par défaut). À lancer après avoir commité et poussé.
set -euo pipefail
cd "$(dirname "$0")/.."
v=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' custom_components/energy_manager/manifest.json)
commit=${1:-HEAD}
notes=$(awk -v v="$v" '$0 ~ "^## \\["v"\\]" {f=1; next} /^## \[/ {f=0} f' CHANGELOG.md | sed '/./,$!d')
[ -n "$notes" ] || { echo "Pas de section [$v] dans CHANGELOG.md" >&2; exit 1; }
git rev-parse -q --verify "refs/tags/v$v" >/dev/null && { echo "Le tag v$v existe déjà : changer la version" >&2; exit 1; }
git tag -a "v$v" "$commit" -m "Version $v"
git push origin "v$v"
gh release create "v$v" --title "$v" --notes "$notes" --latest
echo "Version $v publiée"
