#!/usr/bin/env bash
# Étape 0 : environnement Python, SUMO, dossiers. À lancer une fois, depuis la racine du projet
# (sur la machine du banc ET sur la machine d'analyse si ce n'est pas la même).
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
echo "== Python : $($PY --version)"
$PY -m venv .venv
# shellcheck disable=SC1091
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

SUMO_HOME_VALUE="$(python -c 'import sumo; print(sumo.SUMO_HOME)')"
cat > .env <<EOF
export SUMO_HOME="${SUMO_HOME_VALUE}"
export PATH="${SUMO_HOME_VALUE}/bin:\$PATH"
export HERALD_CONFIG="\${HERALD_CONFIG:-$(pwd)/config/herald.yaml}"
EOF
echo "== Fichier .env écrit (SUMO_HOME=${SUMO_HOME_VALUE})"

echo "== Outils système du banc free5GC : bench/00_host_setup.sh les installe (Docker à installer avant)."

mkdir -p data/raw data/bench results
chmod +x ./*.sh bench/*.sh
echo
echo "Terminé. Pour chaque nouveau terminal :"
echo "   source .venv/bin/activate && source .env"
