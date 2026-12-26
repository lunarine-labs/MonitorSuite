#!/usr/bin/env bash
set -euo pipefail

dashboard=false
python=false
robin=false
package=false

if git cat-file -e "${BASE_SHA}^{commit}" 2>/dev/null; then
  changes="$(mktemp)"
  trap 'rm -f "$changes"' EXIT
  git diff --name-only --no-renames -z "$BASE_SHA" "$GITHUB_SHA" > "$changes"
  while IFS= read -r -d '' path; do
    case "$path" in
      .github/*|windows/*|launchers/*|*.cmd|.gitattributes|.gitignore)
        dashboard=true; python=true; robin=true; package=true; break ;;
      RELEASE.md) python=true; package=true ;;
      docs/*|README.md|README.en.md|LICENSE|NOTICE.md) ;;
      dashboard/*) dashboard=true ;;
      shared/robin_*) dashboard=true; python=true; robin=true ;;
      apps/bili-*|apps/douyin-recorder/*|apps/twitch-live/*|shared/*)
        dashboard=true; python=true ;;
      extensions/*|tools/*) python=true ;;
      services/robin-relay/*) robin=true ;;
      *) dashboard=true; python=true; robin=true ;;
    esac
  done < "$changes"
else
  echo 'Comparison base unavailable; running every component.'
  dashboard=true
  python=true
  robin=true
  package=true
fi

printf 'dashboard=%s\npython=%s\nrobin=%s\n' "$dashboard" "$python" "$robin" >> "$GITHUB_OUTPUT"
printf 'package=%s\n' "$package" >> "$GITHUB_OUTPUT"
