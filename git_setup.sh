#!/usr/bin/env bash
# Une seule fois par machine : git, identité, .gitignore, accès GitHub, dépôt distant. Aucun droit admin requis.
#   ./git_setup.sh "Prénom Nom" "email"
# Options : AUTH=https (jeton GitHub au lieu d'une clé SSH) ; REMOTE_URL=... (autre dépôt) ; BRANCH=... (défaut main)
set -euo pipefail
cd "$(dirname "$0")"
NAME="${1:-}"
EMAIL="${2:-}"
REPO="khsoukaina/Herald-5G"
AUTH="${AUTH:-ssh}"
BRANCH="${BRANCH:-main}"
die() { echo; echo "ARRÊT : $*"; exit 1; }

command -v git >/dev/null || die "git n'est pas installé. Tant que tu as les droits admin : sudo apt install -y git
         Sans droits admin : conda install -c conda-forge git (dans ton environnement conda)"
echo "git $(git --version | awk '{print $3}')"

# 1. dépôt local et branche
if ! git rev-parse --git-dir >/dev/null 2>&1; then
  git init -q
  git symbolic-ref HEAD "refs/heads/$BRANCH"
  echo "dépôt git créé dans $PWD (branche $BRANCH)"
fi
cur="$(git symbolic-ref --short HEAD 2>/dev/null)" || die "HEAD détachée : git switch $BRANCH, puis relance"
if [ "$cur" != "$BRANCH" ]; then
  if [ "$cur" = "master" ]; then
    git branch -m master "$BRANCH" 2>/dev/null || git symbolic-ref HEAD "refs/heads/$BRANCH"
    echo "branche master renommée $BRANCH"
  else
    die "tu es sur la branche $cur ; relance avec BRANCH=$cur ./git_setup.sh ..."
  fi
fi

# 2. identité (pour ce dépôt seulement)
[ -n "$NAME" ] && git config user.name "$NAME"
[ -n "$EMAIL" ] && git config user.email "$EMAIL"
[ -n "$(git config user.name || true)" ] && [ -n "$(git config user.email || true)" ] \
  || die "identité manquante : ./git_setup.sh \"Prénom Nom\" \"email\""
echo "identité : $(git config user.name) <$(git config user.email)>"

# 3. .gitignore : bloc HERALD (remplacé s'il existe déjà, le reste du fichier est gardé)
BLOCK=$(cat <<'IGN'
# >>> HERALD (git_setup.sh)
# environnement et caches
.venv/
__pycache__/
*.py[cod]
.ipynb_checkpoints/
.pytest_cache/
# données brutes et dérivées, captures du banc : pas sur GitHub (taille, licences des jeux de données)
data/
# captures, archives
*.pcap
*.pcapng
*.zip
*.tar
*.tar.gz
*.tgz
# secrets
.env
*.pem
id_rsa*
id_ed25519*
.git-credentials
# tableaux périmés, fichiers temporaires
results/**/_obsolete/
*.tmp
# <<< HERALD
IGN
)
if [ -f .gitignore ] && grep -q '^# >>> HERALD' .gitignore; then
  awk '/^# >>> HERALD/{skip=1} !skip{print} /^# <<< HERALD/{skip=0}' .gitignore > .gitignore.new
  mv .gitignore.new .gitignore
fi
[ -s .gitignore ] && [ -n "$(tail -c1 .gitignore)" ] && echo >> .gitignore
printf '%s\n' "$BLOCK" >> .gitignore
echo ".gitignore à jour (data/, .venv, captures et secrets exclus)"

# 4. accès à GitHub
case "$AUTH" in
  ssh)
    URL="${REMOTE_URL:-git@github.com:$REPO.git}"
    command -v ssh >/dev/null || die "ssh absent : sudo apt install -y openssh-client (tant que tu es admin), ou AUTH=https"
    KEY="$HOME/.ssh/id_ed25519"
    mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
    if [ ! -f "$KEY" ]; then
      echo; echo "création d'une clé SSH (une phrase de passe est conseillée ; Entrée = aucune)"
      ssh-keygen -t ed25519 -C "$(git config user.email)" -f "$KEY"
    fi
    echo; echo "Clé publique (à ajouter une fois sur https://github.com/settings/keys -> New SSH key) :"
    cat "$KEY.pub"
    read -r -p "Entrée quand la clé est ajoutée sur GitHub (ou si elle l'est déjà)... " _
    out="$(ssh -T -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new git@github.com 2>&1 || true)"
    if ! grep -q "successfully authenticated" <<<"$out"; then
      if grep -qi "permission denied" <<<"$out"; then
        die "GitHub refuse la clé : vérifie qu'elle est ajoutée au bon compte, puis relance"
      fi
      echo "port 22 injoignable ($out) : essai par le port 443"
      out="$(ssh -T -p 443 -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new git@ssh.github.com 2>&1 || true)"
      grep -qi "permission denied" <<<"$out" && die "GitHub refuse la clé : vérifie qu'elle est ajoutée au bon compte"
      grep -q "successfully authenticated" <<<"$out" \
        || die "GitHub injoignable en SSH (ports 22 et 443 ; réseau du labo ?) : relance avec AUTH=https ./git_setup.sh"
      if grep -qiE '^[[:space:]]*Host[[:space:]]+github\.com[[:space:]]*$' "$HOME/.ssh/config" 2>/dev/null; then
        die "le port 443 marche, mais ~/.ssh/config a déjà une entrée github.com : mets-y HostName ssh.github.com et Port 443"
      fi
      printf '\nHost github.com\n  HostName ssh.github.com\n  Port 443\n  User git\n' >> "$HOME/.ssh/config"
      chmod 600 "$HOME/.ssh/config"
      echo "SSH passe désormais par le port 443 (~/.ssh/config)"
    fi
    echo "GitHub : $(grep -o 'Hi [^!]*!' <<<"$out" | head -1 || true) (le compte doit avoir accès à $REPO)"
    ;;
  https)
    URL="${REMOTE_URL:-https://github.com/$REPO.git}"
    git config credential.helper store
    echo "HTTPS : à la première connexion, nom d'utilisateur = ton compte GitHub, mot de passe = un JETON"
    echo "  (github.com > Settings > Developer settings > Fine-grained tokens, dépôt Herald-5G, Contents : Read and write)."
    echo "  Il sera gardé en clair dans ~/.git-credentials, lisible par ton compte seulement."
    ;;
  none) URL="${REMOTE_URL:?REMOTE_URL requis avec AUTH=none}" ;;
  *) die "AUTH = ssh, https ou none" ;;
esac

# 5. dépôt distant
if git remote get-url origin >/dev/null 2>&1; then git remote set-url origin "$URL"; else git remote add origin "$URL"; fi
set +e
git ls-remote origin >/dev/null 2>/tmp/herald_git_err.txt
rc=$?
set -e
[ $rc -eq 0 ] || die "dépôt $URL inaccessible : $(grep -m1 -iE "fatal|error|denied|could not" /tmp/herald_git_err.txt || tail -1 /tmp/herald_git_err.txt) (existe-t-il ? ton compte y a-t-il accès ?)"
echo "dépôt distant : $URL (accessible)"
chmod +x git_push.sh git_pull.sh 2>/dev/null || true
echo; echo "Prêt. Sauvegarder : ./git_push.sh \"message\"   ·   Récupérer : ./git_pull.sh"
