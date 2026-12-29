#!/usr/bin/env bash
# Ablation de HERALD à temps de tour égal : sans IA, et avec un budget de risque uniforme.
# Garde tous les runs déjà faits (62 --reprendre) : seules les 2 variantes sont simulées (2 × 15 ρ × 5 graines).
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1
C=(--config config/berlin.yaml)
S=(--rewarn on --brake-margin 1)
T=results/berlin/tables
step() { echo; echo "=================== $* ($(( SECONDS / 60 )) min)"; }
stop() { echo "ARRÊT : $*" >&2; exit 1; }

grep -q "def fig7_ablation" 80_paper_figures.py || stop "correctif d'ablation absent (/tmp/p_abl.py)"
grep -q -- "--reprendre" 62_iso_efficiency.py   || stop "62 sans --reprendre (/tmp/p_mon2.py)"
python - <<'PY' || stop "config/berlin.yaml ne voit pas les politiques d'ablation"
from herald.config import load_config
c = load_config("config/berlin.yaml")
need = {"B6r_herald_sans_ia", "B6u_herald_uniforme"}
assert need <= set(c["policies"]) and need <= set(c["iso"]["tuned"]), c["iso"]["tuned"]
print("politiques d'ablation vues :", c["iso"]["tuned"])
PY
RHO=$(cat "$T/rho_operating.txt")

step "1. simulations d'ablation (62 --reprendre)"
python 62_iso_efficiency.py "${C[@]}" "${S[@]}" --reprendre

step "2. résumé de l'ablation (meilleur réglage de chaque variante dans chaque budget)"
python - <<'PY'
import pandas as pd
t = pd.read_csv("results/berlin/tables/iso_efficiency.csv")
pols = ["B0_full", "B5_nef_ia", "B6_herald_ia", "B6r_herald_sans_ia", "B6u_herald_uniforme"]
lab = {"B0_full": "NEF standard", "B5_nef_ia": "NEF + IA", "B6_herald_ia": "HERALD (avec IA)",
       "B6r_herald_sans_ia": "HERALD sans IA", "B6u_herald_uniforme": "HERALD budget uniforme"}
for b, sub in t.groupby("budget_pct"):
    print(f"\nbudget +{b:g} % :")
    for p in pols:
        r = sub[sub["policy"] == p]
        if len(r):
            r = r.iloc[0]
            par = "" if pd.isna(r["param"]) else f"ρ = {r['param']:g}"
            print(f"   {lab[p]:24s} {'' if r['in_budget'] else 'HORS BUDGET '}{par:9s} trop vite {r['exposure_pct']:5.1f} %"
                  f"   tour {r['lap_overhead_pct']:+5.1f} %")
PY

step "3. figures et tableaux (80), dont fig7_ablation et tab_ablation.tex"
python 80_paper_figures.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO" --traj "rwon_bm1_herald_rho$RHO" --rho "$RHO"
step "terminé"
