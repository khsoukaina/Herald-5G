#!/usr/bin/env bash
# SCÉNARIO DE BOUT EN BOUT, en une commande :
#   1. traces -> comparaison des 5 modèles -> modèle retenu + seuil θ* (20, 21, 22)
#   2. free5GC : cœur, abonné, UE, AF, abonnements NEF, moniteur QoS, NWDAF avec le modèle retenu
#      -> épisodes de dégradation -> rejeu des traces (le NWDAF prédit, l'alerte passe par le vrai NEF)
#      -> contrôle de l'alerte native -> délais SBI -> bilan (bench/run_bench.sh)
#   3. préavis par source -> tables de vitesse -> ligne SUMO -> balayage -> benchmark -> figures
#   4. vérification maillon par maillon (70_check_e2e.py)
#
#   ./run_e2e.sh --demo --quick        essai court sur la trace SYNTHÉTIQUE (environ 1 h)
#   ./run_e2e.sh --demo                complet sur la trace synthétique
#   ./run_e2e.sh                       vos traces (config/herald.yaml)
#   ./run_e2e.sh --config config/berlin.yaml   une autre configuration (ex. traces Berlin V2X)
#   ./run_e2e.sh --reps 30 --profiles step,ramp,loss    options passées à la campagne du banc
#   --no-bench    sans free5GC (réutilise les mesures du banc déjà faites)
#   FROM=bench ./run_e2e.sh --demo     reprendre à une étape : traces | bench | analysis | check
set -euo pipefail
export PYTHONUNBUFFERED=1
cd "$(dirname "$0")"
CFG_IN="${HERALD_CONFIG:-}"
# shellcheck disable=SC1091
source .venv/bin/activate
# shellcheck disable=SC1091
source .env
if [ -n "$CFG_IN" ]; then export HERALD_CONFIG="$CFG_IN"; else unset HERALD_CONFIG; fi

QUICK=0; BENCH=1; BENCH_ARGS=()
ARGS=("$@"); set --
for ((i = 0; i < ${#ARGS[@]}; i++)); do
  if [ "${ARGS[$i]}" = "--config" ]; then i=$((i + 1)); HERALD_CONFIG="$(realpath "${ARGS[$i]}")"; export HERALD_CONFIG; else set -- "$@" "${ARGS[$i]}"; fi
done
for a in "$@"; do
  case "$a" in
    --demo) export HERALD_CONFIG="$PWD/config/demo.yaml" ;;
    --quick) QUICK=1; BENCH_ARGS+=(--quick) ;;
    --no-bench) BENCH=0 ;;
    *) BENCH_ARGS+=("$a") ;;
  esac
done
export HERALD_CONFIG="${HERALD_CONFIG:-$PWD/config/herald.yaml}"
FROM="${FROM:-traces}"
case "$FROM" in traces|bench|analysis|check) ;; *) echo "FROM inconnu : $FROM (traces|bench|analysis|check)"; exit 1 ;; esac
order() { case "$1" in traces) echo 1 ;; bench) echo 2 ;; analysis) echo 3 ;; check) echo 4 ;; esac; }
todo() { [ "$(order "$1")" -ge "$(order "$FROM")" ]; }

DATA="$(python -m herald.config get project.data_dir)"
RES="$(python -m herald.config get project.results_dir)"
LOG="$RES/e2e_$(date +%Y%m%d-%H%M%S).log"
mkdir -p "$RES"
exec > >(tee -a "$LOG") 2>&1
t0=$(date +%s)
step() { echo; echo "=================== $* ($(( ($(date +%s) - t0) / 60 )) min)"; }

step "0. configuration : $HERALD_CONFIG (journal complet : $LOG)"
if [ "$HERALD_CONFIG" = "$PWD/config/demo.yaml" ]; then
  echo "   ATTENTION : trace SYNTHÉTIQUE. Ces résultats valident la chaîne, ils ne vont pas dans le papier."
  [ -f "$DATA/raw/demo_trace.csv" ] || python 20_make_demo_trace.py
fi
missing=0
for f in $(python -m herald.config get traces.files --sep " "); do
  if [ -f "$f" ]; then echo "   trace OK : $f"; else echo "   trace MANQUANTE : $f"; missing=1; fi
done
[ "$missing" = 0 ] || { echo "Mettez vos traces dans data/raw/ (traces.files, traces.columns), ou utilisez --demo."; exit 1; }
python - <<'PY'
import importlib
for m in ("sklearn", "lightgbm", "xgboost", "catboost", "traci", "sumolib"):
    try:
        importlib.import_module(m); print(f"   module OK : {m}")
    except ImportError:
        print(f"   module ABSENT : {m}  ->  pip install -r requirements.txt")
PY
command -v sumo >/dev/null || echo "   ATTENTION : sumo introuvable (SUMO_HOME dans .env ?)"

if todo traces; then
  step "1. traces et choix du modèle (5 modèles de boosting)"
  python 21_prepare_traces.py
  python 22_train_predictor.py
  column -s, -t < "$RES/tables/model_selection.csv" | cut -c1-160 || true
fi

if todo bench && [ "$BENCH" = 1 ]; then
  step "2. banc free5GC (NWDAF avec le modèle retenu, alertes par le vrai NEF)"
  if [ -d "$DATA/bench" ] && [ -n "$(ls -A "$DATA/bench" 2>/dev/null)" ]; then
    old="$DATA/bench.ancien-$(date +%Y%m%d-%H%M%S)"
    mv "$DATA/bench" "$old"
    mkdir -p "$DATA/bench"
    for keep in compose_file built_ref; do [ -f "$old/$keep" ] && cp "$old/$keep" "$DATA/bench/"; done
    echo "   mesures précédentes archivées : $old"
  fi
  if [ "$(docker inspect -f '{{.State.Running}}' nef 2>/dev/null)" != "true" ]; then bench/01_core_up.sh; fi
  bench/02_provision_ue.sh
  bench/run_bench.sh "${BENCH_ARGS[@]}"
elif todo bench; then
  step "2. banc sauté (--no-bench) : on réutilise $DATA/bench"
fi

if todo analysis; then
  step "3. préavis, vitesses, SUMO, benchmark, figures"
  QUICK="$QUICK" ./run_analysis.sh
fi

step "4. vérification de bout en bout"
python 70_check_e2e.py
echo
echo "terminé en $(( ($(date +%s) - t0) / 60 )) min ; journal : $LOG"
