#!/usr/bin/env bash
# Sauvegarde sur GitHub : ajoute, contrôle (taille, secrets), commite, intègre ce qui est déjà sur GitHub, pousse.
#   ./git_push.sh "message"        (sans message : « sauvegarde <date> »)
set -euo pipefail
cd "$(dirname "$0")"
BRANCH="${BRANCH:-main}"
MAX_MB="${MAX_MB:-50}"          # GitHub refuse les fichiers de plus de 100 Mo et prévient dès 50 Mo
WARN_MB="${WARN_MB:-300}"
MSG="${1:-sauvegarde $(date '+%Y-%m-%d %H:%M')}"
die() { echo; echo "ARRÊT : $*"; exit 1; }

command -v git >/dev/null || die "git absent"
git rev-parse --git-dir >/dev/null 2>&1 || die "pas encore de dépôt git ici : lance d'abord ./git_setup.sh"
git remote get-url origin >/dev/null 2>&1 || die "pas de dépôt distant : lance d'abord ./git_setup.sh"
[ -n "$(git config user.email || true)" ] || die "identité git absente : lance d'abord ./git_setup.sh"
GD="$(git rev-parse --git-dir)"
{ [ -d "$GD/rebase-merge" ] || [ -d "$GD/rebase-apply" ]; } && die "un rebase est en cours : git status, règle-le (ou git rebase --abort), puis relance"
[ -f "$GD/MERGE_HEAD" ] && die "une fusion est en cours : git status, règle-la (ou git merge --abort), puis relance"
cur="$(git symbolic-ref --short HEAD 2>/dev/null)" || die "HEAD détachée : git switch $BRANCH"
[ "$cur" = "$BRANCH" ] || die "tu es sur la branche $cur, pas $BRANCH"

echo "1. ajout des fichiers (sauf ceux de .gitignore)"
git add -A

echo "2. contrôle de la taille (fichiers de plus de $MAX_MB Mo refusés)"
big=""
total=0
while IFS= read -r -d '' f; do
  [ -f "$f" ] || continue
  s=$(stat -c %s -- "$f")
  total=$((total + s))
  [ "$s" -gt $((MAX_MB * 1048576)) ] && big+="   $f ($((s / 1048576)) Mo)"$'\n'
done < <(git diff --cached --name-only -z --diff-filter=AM)
if [ -n "$big" ]; then
  git reset -q
  die "fichiers trop gros pour GitHub (rien n'a été commité) :
$big   -> ajoute-les à .gitignore (après le bloc HERALD), puis relance"
fi
if [ "$total" -gt $((WARN_MB * 1048576)) ]; then
  read -r -p "   $((total / 1048576)) Mo à envoyer : continuer ? [o/N] " ok
  [[ "$ok" =~ ^[oOyY]$ ]] || { git reset -q; die "annulé, rien n'a été commité"; }
fi

echo "3. recherche de secrets (jetons, clés privées)"
PAT='gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|nvapi-[A-Za-z0-9_-]{20,}'
sec="$(git grep --cached -I -c -E "$PAT" 2>/dev/null || true)"
if [ -n "$sec" ]; then
  git reset -q
  die "secret probable dans (fichier:nombre de lignes) :
$sec
   -> retire-le du fichier (ou ajoute le fichier à .gitignore), puis relance. Rien n'a été commité."
fi

echo "4. commit"
if git diff --cached --quiet; then
  echo "   rien de nouveau à commiter"
else
  git commit -q -m "$MSG"
  echo "   $(git log -1 --format='%h %s')"
fi
git rev-parse --verify -q HEAD >/dev/null || die "aucun fichier à sauvegarder"

echo "5. synchronisation avec GitHub"
set +e
git ls-remote --exit-code --heads origin "$BRANCH" >/dev/null 2>/tmp/herald_git_err.txt
rc=$?
set -e
if [ $rc -eq 128 ]; then
  die "GitHub injoignable ou accès refusé : $(grep -m1 -iE "fatal|error|denied|could not" /tmp/herald_git_err.txt || tail -1 /tmp/herald_git_err.txt)"
elif [ $rc -eq 0 ]; then
  git fetch -q origin "$BRANCH"
  R="origin/$BRANCH"
  if git merge-base --is-ancestor "$R" HEAD; then
    :                                                   # GitHub n'a rien de plus : simple envoi
  elif ! git merge-base HEAD "$R" >/dev/null; then
    # historique sans lien : accepté SEULEMENT pour le contenu initial créé sur GitHub (README, licence, .gitignore)
    nrem="$(git rev-list --count "$R")"
    others="$(git ls-tree -r --name-only "$R" | grep -viE '^(README(\.[A-Za-z]+)?|LICEN[CS]E(\.[A-Za-z]+)?|\.gitignore|\.gitattributes)$' || true)"
    if [ "$nrem" -gt 3 ] || [ -n "$others" ]; then
      die "GitHub contient déjà un autre historique ($nrem commits ; par exemple $(head -3 <<<"$others" | tr '\n' ' '))
   et ce dossier n'en vient pas. Rien n'a été envoyé. Sur une nouvelle machine, pars d'un git clone (voir les instructions)."
    fi
    echo "   le dépôt GitHub a seulement son contenu initial (README, licence...) : fusion, ta version gagne en cas de conflit"
    git merge -q --allow-unrelated-histories -X ours -m "Intègre le contenu initial du dépôt GitHub" "$R" \
      || die "fusion impossible : git status, puis git merge --abort et écris-moi"
    added="$(git diff --name-only --diff-filter=A HEAD^1 HEAD)"
    [ -n "$added" ] && echo "   fichiers venus de GitHub : $(echo "$added" | tr '\n' ' ')"
  else
    echo "   GitHub a des changements que tu n'as pas (autre machine ?) : ils sont intégrés avant l'envoi"
    git rebase -q "$R" || die "conflit pendant l'intégration. Fichiers en conflit :
$(git diff --name-only --diff-filter=U)
   -> corrige-les, puis git add <fichier> et git rebase --continue, puis relance ./git_push.sh
   -> ou annule tout : git rebase --abort"
  fi
fi
git push -q -u origin "$BRANCH"
echo; echo "Sauvegardé sur GitHub : $(git log -1 --format='%h %s') ($(git rev-list --count HEAD) commits)"
