#!/usr/bin/env bash
# TOUT D'UN SEUL COUP, sur la machine du banc :
#   1. traces -> comparaison des 4 modèles -> modèle retenu (21, 22)
#   2. cœur free5GC + abonné (01, 02), puis banc complet : épisodes, rejeu des traces avec le NWDAF,
#      contrôle de l'alerte native (bench/run_bench.sh)
#   3. préavis, vitesses, SUMO, balayage, benchmark avec / sans HERALD, figures (run_analysis.sh)
#   ./run_all.sh                 campagne complète (plusieurs heures)
#   ./run_all.sh --quick         essai court de toute la chaîne (environ 1 h)
#   ./run_all.sh --reps 30 --profiles step,ramp,loss    options transmises à la campagne du banc
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck disable=SC1091
source .venv/bin/activate
# shellcheck disable=SC1091
source .env
export HERALD_CONFIG="${HERALD_CONFIG:-$(pwd)/config/herald.yaml}"

QUICK=0
for a in "$@"; do [ "$a" = "--quick" ] && QUICK=1; done

echo "== 0. vérification des traces"
missing=0
for f in $(python -m herald.config get traces.files --sep " "); do
  if [ ! -f "$f" ]; then echo "   MANQUANT : $f"; missing=1; else echo "   OK : $f"; fi
done
if [ "$missing" = 1 ]; then
  echo "Mettez vos traces dans data/raw/ et renseignez traces.files et traces.columns dans config/herald.yaml."
  exit 1
fi

echo "== 1. traces et choix du modèle d'IA"
./run_traces.sh

echo "== 2. banc free5GC"
if [ "$(docker inspect -f '{{.State.Running}}' nef 2>/dev/null)" != "true" ]; then bench/01_core_up.sh; fi
bench/02_provision_ue.sh
bench/run_bench.sh "$@"

echo "== 3. analyse, SUMO, benchmark, figures"
QUICK="$QUICK" ./run_analysis.sh

echo "== terminé. À regarder :"
echo "   results/tables/model_selection.csv   comparaison des modèles d'IA"
echo "   results/tables/bench_notice.csv      préavis mesuré sur free5GC, par seuil et par charge"
echo "   results/tables/benchmark_bench.csv   banc : alerte native, moniteur, NWDAF"
echo "   results/tables/benchmark.csv         SUMO : avec et sans HERALD"
echo "   results/figures/                     toutes les figures"
