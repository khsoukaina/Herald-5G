#!/usr/bin/env bash
# VOLET IA (proactif et prédictif), seul :
#   1. 21  prépare les traces radio
#   2. 22  compare les 4 modèles de boosting (validation dans le temps), garde le meilleur -> data/predictor/model.pkl
#   3. banc free5GC : le NWDAF charge ce modèle, les vrais passages sont rejoués en temps réel,
#      chaque alerte du NWDAF passe par le vrai NEF jusqu'à l'AF
#   4. bilan : préavis réellement livré par le NWDAF, comparé au moniteur et à l'alerte native
#
#   ./run_ai.sh              tout, sur vos traces (config/herald.yaml)
#   ./run_ai.sh --no-bench   seulement 21 + 22 (comparaison des modèles), sans free5GC
#   ./run_ai.sh --demo       toute la chaîne sur la trace SYNTHÉTIQUE (test seulement, jamais dans le papier)
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck disable=SC1091
source .venv/bin/activate
# shellcheck disable=SC1091
source .env

BENCH=1
for a in "$@"; do
  case "$a" in
    --no-bench) BENCH=0 ;;
    --demo) export HERALD_CONFIG="$PWD/config/demo.yaml" ;;
    *) echo "option inconnue : $a"; exit 1 ;;
  esac
done
export HERALD_CONFIG="${HERALD_CONFIG:-$PWD/config/herald.yaml}"
echo "== configuration : $HERALD_CONFIG"
DATA="$(python -m herald.config get project.data_dir)"
RES="$(python -m herald.config get project.results_dir)"

if [ "$HERALD_CONFIG" = "$PWD/config/demo.yaml" ] && [ ! -f "$DATA/raw/demo_trace.csv" ]; then
  python 20_make_demo_trace.py
fi

echo "== 0. vérification des traces ($HERALD_CONFIG)"
missing=0
for f in $(python -m herald.config get traces.files --sep " "); do
  if [ -f "$f" ]; then echo "   OK : $f"; else echo "   MANQUANT : $f"; missing=1; fi
done
if [ "$missing" = 1 ]; then
  echo
  echo "Aucune trace réelle trouvée. Deux possibilités :"
  echo "  1. copiez vos fichiers de traces dans data/raw/, puis renseignez traces.files et traces.columns"
  echo "     dans config/herald.yaml ;"
  echo "  2. en attendant, testez avec la trace synthétique : ./run_ai.sh --demo --no-bench"
  exit 1
fi

echo "== 1. traces"
python 21_prepare_traces.py
echo "== 2. comparaison des modèles et modèle retenu"
python 22_train_predictor.py
echo
column -s, -t < "$RES/tables/model_selection.csv" 2>/dev/null || cat "$RES/tables/model_selection.csv"

if [ "$BENCH" = 1 ]; then
  echo "== 3. NWDAF + rejeu des traces sur free5GC"
  if [ "$(docker inspect -f '{{.State.Running}}' nef 2>/dev/null)" != "true" ]; then bench/01_core_up.sh; fi
  bench/02_provision_ue.sh
  SKIP_CAMPAIGN=1 SKIP_NATIVE=1 bench/run_bench.sh
  echo "== 4. préavis livré sur le banc, par source"
  column -s, -t < "$RES/tables/bench_replay_notice.csv" 2>/dev/null || echo "(pas de rejeu : voir data/bench/nwdaf.out)"
fi
echo "== terminé"
echo "   $RES/tables/model_selection.csv      comparaison des 4 modèles (le retenu : selected = True)"
echo "   $RES/figures/fig_model_selection.png figure de la comparaison"
echo "   $DATA/predictor/metrics.json         performances du modèle retenu sur les passages de test"
[ "$BENCH" = 1 ] && echo "   $RES/tables/bench_replay_notice.csv  préavis réellement livré sur free5GC (NWDAF, moniteur)"
exit 0
