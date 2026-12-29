#!/bin/bash
# Sauvegarde sur GitHub :  ./sauver.sh "message"
cd "$(dirname "$0")"
git add -A
git diff --cached --quiet || git commit -q -m "${1:-sauvegarde $(date '+%Y-%m-%d %H:%M')}"
git pull -q --rebase origin main && git push -q origin main && echo "OK : sauvegardé sur GitHub"
