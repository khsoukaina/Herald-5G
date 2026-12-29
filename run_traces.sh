#!/usr/bin/env bash
# Traces radio -> prédicteur. À lancer AVANT le banc si vous voulez mesurer le NWDAF et rejouer les traces :
# 21 prépare les traces (data/traces), 22 entraîne le prédicteur et écrit le modèle chargé par le NWDAF.
set -euo pipefail
cd "$(dirname "$0")"
export HERALD_CONFIG="${HERALD_CONFIG:-$(pwd)/config/herald.yaml}"
echo "== configuration : $HERALD_CONFIG"
python 21_prepare_traces.py
python 22_train_predictor.py
