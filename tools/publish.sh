#!/usr/bin/env bash
# Actions の中で docs/ の変更を commit して main に push する（.github/workflows/gemini.yml が使う）。
set -euo pipefail
git config user.name  "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add docs
if git diff --cached --quiet; then
  echo "変更なし。コミットしません。"
  exit 0
fi
git commit -q -m "$1"
for i in 1 2 3 4; do
  git pull --rebase origin main && git push origin HEAD:main && exit 0
  echo "push に失敗。$((2 ** i)) 秒待って再試行します。"
  sleep $((2 ** i))
done
echo "push に失敗しました" >&2
exit 1
