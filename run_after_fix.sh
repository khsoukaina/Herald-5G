#!/usr/bin/env bash
# Après les correctifs du moniteur, de la grille de ρ et des figures : ne relance que ce qui change.
#   ./run_after_fix.sh             (budget +10 % par défaut ; BUDGET=25 ./run_after_fix.sh pour un autre)
set -euo pipefail
cd "$(dirname "$0")"
C=(--config config/berlin.yaml)
S=(--rewarn on --brake-margin 1)
T=results/berlin/tables
SEEDS=(1 2 3 4 5 6 7 8 9 10)
BUDGET="${BUDGET:-10}"
step() { echo; echo "=================== $* ($(( SECONDS / 60 )) min)"; }
stop() { echo "ARRÊT : $*" >&2; exit 1; }

grep -q "sprt_no_promise" herald/sim.py          || stop "correctif du moniteur absent (/tmp/p_mon2.py)"
grep -q -- "--reprendre" 62_iso_efficiency.py     || stop "62 sans --reprendre (/tmp/p_mon2.py)"
grep -q "def smooth_path" 80_paper_figures.py     || stop "nouveau style des figures absent (/tmp/p_style.py)"
grep -q -- "--avec-herald" 64_trajectories.py     || stop "64 sans --avec-herald (/tmp/p_viz.py)"
OLD=$(cat "$T/rho_operating.txt" 2>/dev/null || echo "")

step "1. comparaison à temps de tour égal : seulement les nouveaux ρ (2,5 ; 3 ; 4)"
python 62_iso_efficiency.py "${C[@]}" "${S[@]}" --reprendre
RHO=$(python - "$BUDGET" <<'PY'
import sys
import pandas as pd
b = float(sys.argv[1])
t = pd.read_csv("results/berlin/tables/iso_efficiency.csv")
r = t[(t["policy"] == "B6_herald_ia") & (t["budget_pct"] == b) & t["in_budget"]]
print(f"{float(r['param'].iloc[0]):g}" if len(r) else "")
PY
)
[ -n "$RHO" ] || stop "aucun ρ de HERALD dans le budget de +$BUDGET %"
echo "$RHO" > "$T/rho_operating.txt"
echo "   ρ retenu (budget +$BUDGET %) : $RHO (avant : ${OLD:-inconnu})"

if [ "$RHO" != "$OLD" ]; then
  step "2. le ρ a changé : scénarios (63) refaits au nouveau ρ, 3 variantes"
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}"
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}" --notice bench
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}" --notice bench --schedule passes
else
  step "2. ρ inchangé : les scénarios (63) déjà faits restent valables"
fi

step "3. moniteur de contrat corrigé (67) : au ρ retenu, puis à ρ = 0,5 (où la loi fait de vraies promesses)"
python 67_monitor_check.py "${C[@]}" "${S[@]}" --policy B6_herald_ia --rho "$RHO"
python 67_monitor_check.py "${C[@]}" "${S[@]}" --policy B6_herald_ia --rho 0.5

step "4. trajectoires avec HERALD (64) et incertitudes (68)"
python 64_trajectories.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO"
python 68_uncertainty.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO"

step "5. figures et tableaux du papier (80)"
python 80_paper_figures.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO" --traj "rwon_bm1_herald_rho$RHO" --rho "$RHO"

step "terminé"
echo "   figures : results/berlin/figures/paper/   tableaux : results/berlin/tables/paper/ (dont tab_robustness.tex)"
