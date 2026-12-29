#!/usr/bin/env bash
# Test de bout en bout SANS banc ni vraies traces : trace synthétique + délais de secours.
# Sert uniquement à vérifier que tout s'installe et s'enchaîne sur votre machine (quelques minutes).
set -euo pipefail
cd "$(dirname "$0")"
HERALD_CONFIG="$PWD/config/demo.yaml"
export HERALD_CONFIG
echo "== configuration : $HERALD_CONFIG (données SYNTHÉTIQUES)"
python 20_make_demo_trace.py
python 21_prepare_traces.py
python 22_train_predictor.py
python 30_compose_notice.py
python 31_speed_tables.py
python 40_build_sumo_line.py
python 41_run_closed_loop.py --policy B4_herald_fleet --laps 2
python 42_sweep.py --quick --clean
python 50_figures.py
echo "== test terminé : voir results/demo/figures (aucune de ces valeurs n'est un résultat)"
