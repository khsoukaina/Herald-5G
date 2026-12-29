#!/usr/bin/env bash
# Récupère la dernière version depuis GitHub (travail fait sur une autre machine), sans perdre de travail local.
#   ./git_pull.sh
set -euo pipefail
cd "$(dirname "$0")"
BRANCH="${BRANCH:-main}"
die() { echo; echo "ARRÊT : $*"; exit 1; }

command -v git >/dev/null || die "git absent"
git rev-parse --git-dir >/dev/null 2>&1 || die "pas de dépôt git ici : sur une nouvelle machine, utilise git clone"
git remote get-url origin >/dev/null 2>&1 || die "pas de dépôt distant : lance d'abord ./git_setup.sh"
GD="$(git rev-parse --git-dir)"
{ [ -d "$GD/rebase-merge" ] || [ -d "$GD/rebase-apply" ]; } && die "un rebase est en cours : git status, règle-le (ou git rebase --abort)"
[ -f "$GD/MERGE_HEAD" ] && die "une fusion est en cours : git status, règle-la (ou git merge --abort)"
cur="$(git symbolic-ref --short HEAD 2>/dev/null)" || die "HEAD détachée : git switch $BRANCH"
[ "$cur" = "$BRANCH" ] || die "tu es sur la branche $cur, pas $BRANCH"
if [ -n "$(git status --porcelain)" ]; then
  echo "modifications locales pas encore sauvegardées :"
  git status --short | head -20
  die "sauvegarde-les d'abord (./git_push.sh \"message\") ou mets-les de côté (git stash), puis relance"
fi
git rev-parse --verify -q HEAD >/dev/null || die "dépôt local vide : sur une nouvelle machine, utilise git clone"

set +e
git ls-remote --exit-code --heads origin "$BRANCH" >/dev/null 2>/tmp/herald_git_err.txt
rc=$?
set -e
[ $rc -eq 128 ] && die "GitHub injoignable ou accès refusé : $(grep -m1 -iE "fatal|error|denied|could not" /tmp/herald_git_err.txt || tail -1 /tmp/herald_git_err.txt)"
[ $rc -eq 2 ] && { echo "rien sur GitHub pour l'instant (lance ./git_push.sh)"; exit 0; }
before="$(git rev-parse HEAD)"
git fetch -q origin "$BRANCH"
git rebase -q "origin/$BRANCH" || die "conflit avec tes commits locaux. Fichiers en conflit :
$(git diff --name-only --diff-filter=U)
   -> corrige-les, puis git add <fichier> et git rebase --continue
   -> ou annule tout : git rebase --abort"
after="$(git rev-parse HEAD)"
if [ "$before" = "$after" ]; then
  echo "déjà à jour ($(git log -1 --format='%h %s'))"
  exit 0
fi
echo "nouveautés récupérées :"
git log --oneline "$before..$after" | head -20
if ! git diff --quiet "$before" "$after" -- requirements.txt; then
  if [ -x .venv/bin/pip ]; then
    echo "requirements.txt a changé : mise à jour de .venv"
    .venv/bin/pip install -q -r requirements.txt
  else
    echo "requirements.txt a changé : lance pip install -r requirements.txt dans ton environnement"
  fi
fi
