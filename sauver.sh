#!/bin/bash
# Sauvegarde sur GitHub :  ./sauver.sh "message"   (refuse si le dépôt GitHub contient un autre projet)
cd "$(dirname "$0")" || exit 1
git add -A
git diff --cached --quiet || git commit -q -m "${1:-sauvegarde $(date '+%Y-%m-%d %H:%M')}"
if git ls-remote --exit-code --heads origin main >/dev/null 2>&1; then
  git fetch -q origin main || { echo "ARRÊT : GitHub injoignable"; exit 1; }
  git merge-base HEAD origin/main >/dev/null || { echo "ARRÊT : le dépôt GitHub contient un autre projet. Rien n'a été envoyé."; exit 1; }
  git rebase -q origin/main || { echo "ARRÊT : conflit avec GitHub. Pour annuler : git rebase --abort"; exit 1; }
fi
git push -q -u origin main && echo "OK : sauvegardé sur GitHub"
