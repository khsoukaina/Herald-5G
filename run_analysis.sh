#!/usr/bin/env bash
# Après le banc : préavis par source -> tables de vitesse -> ligne SUMO -> simulations -> benchmark -> figures.
# Ordre complet : ./run_traces.sh -> bench/run_bench.sh -> ./run_analysis.sh   (ou tout d'un coup : ./run_all.sh)
#   QUICK=1 ./run_analysis.sh   version courte (une graine pour le balayage, deux pour le benchmark)
set -euo pipefail
cd "$(dirname "$0")"
export HERALD_CONFIG="${HERALD_CONFIG:-$(pwd)/config/herald.yaml}"
echo "== configuration : $HERALD_CONFIG"
[ -f "$(python -m herald.config get project.data_dir)/traces/samples.parquet" ] || ./run_traces.sh
python 30_compose_notice.py
python 31_speed_tables.py
python 40_build_sumo_line.py
if [ "${QUICK:-0}" = 1 ]; then
  python 42_sweep.py --quick --clean
  python 60_benchmark.py --seeds 1 2
  python 62_iso_efficiency.py --seeds 1 2
else
  python 42_sweep.py --clean
  python 60_benchmark.py
  python 62_iso_efficiency.py
fi
python 50_figures.py
