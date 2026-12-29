#!/usr/bin/env bash
# Finalisation de HERALD (Berlin + contrôle 5G DoNext) : AUCUNE simulation SUMO, aucun banc, quelques minutes.
# Prérequis (déjà faits) : run_after_fix.sh, run_ablation.sh, run_eps1_fix.sh, 25_donext.py convert, 27 une fois.
#   ./run_final_results.sh
# Étapes : vérifications -> 83 ablation appariée -> 27 carte de risque hors échantillon -> 28 qualité de l'IA nécessaire
#          -> 81 tableau 3GPP -> 80 figures du papier -> 84 dossier final (figures, .tex, chiffres clés).
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1
# shellcheck disable=SC1091
[ -n "${VIRTUAL_ENV:-}" ] || source .venv/bin/activate
DS="${DATASET:-berlin}"
CFG="config/$DS.yaml"
export HERALD_CONFIG="$PWD/$CFG"
C=(--config "$CFG")
RES="$(python -m herald.config get project.results_dir)"
T="$RES/tables"
mkdir -p "$T"
LOG="$RES/run_final_results_$(date +%Y%m%d-%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1
step() { echo; echo "=================== $* ($(( SECONDS / 60 )) min)"; }
stop() { echo; echo "ARRÊT : $*"; echo "(journal : $LOG)"; exit 1; }

step "0. vérifications ($CFG -> $RES)"
grep -q "eps1_free" herald/speed.py               || stop "correctif ε = 1 absent (/tmp/p_eps1.py)"
grep -q "sprt_no_promise" herald/sim.py           || stop "moniteur sans correctif (/tmp/p_mon2.py)"
grep -q "def fig7_ablation" 80_paper_figures.py   || stop "80 sans l'ablation (/tmp/p_abl.py)"
grep -q "def smooth_path" 80_paper_figures.py     || stop "80 sans le style des figures (/tmp/p_style.py)"
grep -q "preview_events" 25_donext.py             || stop "25_donext.py sans /tmp/p_donext3.py"
for f in 83_ablation_paired.py 27_risk_map_check.py 28_notice_sensitivity.py 84_key_numbers.py; do
  [ -f "$f" ] || stop "$f absent"
done
[ -f 81_tab_3gpp.py ] || echo "   ATTENTION : 81_tab_3gpp.py absent : le tableau 3GPP ne sera pas produit"
grep -q "ranUeThrouThd" bench/07_nwdaf.py \
  || echo "   ATTENTION : NWDAF sans /tmp/p_nwdaf.py : le tableau 3GPP décrit des champs que ton NWDAF n'envoie pas"
[ -f "$T/iso_efficiency.csv" ] || stop "$T/iso_efficiency.csv absent : 62 non lancé"
[ -f "$T/rho_operating.txt" ]  || stop "$T/rho_operating.txt absent : lance d'abord run_after_fix.sh"
RHO="$(tr -d '[:space:]' < "$T/rho_operating.txt")"
echo "   ρ de fonctionnement : $RHO"
python - "$RES" <<'PY' || stop "runs à temps de tour égal anciens ou incomplets (voir ci-dessus)"
import json
import sys
from pathlib import Path
import numpy as np
import pandas as pd
from herald.config import load_config
cfg = load_config()
ic = cfg["iso"]
files = sorted((Path(sys.argv[1]) / "iso").glob("*.json"))
df = pd.DataFrame([json.load(open(f, encoding="utf-8")) for f in files])
seeds, rhos = list(ic["seeds"]), [float(r) for r in ic["rhos"]]
miss = []
for pol in ic["tuned"]:
    for r in rhos:
        n = int(((df["policy"] == pol) & np.isclose(df["rho"].astype(float), r)).sum())
        if n < len(seeds):
            miss.append(f"{pol} ρ={r:g} ({n}/{len(seeds)})")
for pol in ic.get("fixed", []):
    n = int((df["policy"] == pol).sum())
    if n < len(seeds):
        miss.append(f"{pol} ({n}/{len(seeds)})")
print(f"   runs à temps de tour égal : {len(df)} ; incomplets : {', '.join(miss) if miss else 'aucun'}")
lap0 = df.loc[df["policy"] == "B0_full", "mean_lap_s"].mean()
b6r = df[(df["policy"] == "B6r_herald_sans_ia") & np.isclose(df["rho"].astype(float), max(rhos))]
over = 100 * (b6r["mean_lap_s"].mean() / lap0 - 1) if len(b6r) else np.nan
print(f"   contrôle du correctif ε = 1 : HERALD sans IA au plus grand ρ, tour {over:+.1f} % (doit être proche de 0)")
if miss or not np.isfinite(over) or over > 5:
    sys.exit("runs anciens ou incomplets : relance run_eps1_fix.sh (ou 62 --reprendre) avant de finaliser")
PY

step "1. ablation appariée par graine (83)"
python 83_ablation_paired.py "${C[@]}"

step "2. carte de risque hors échantillon, Berlin et DoNext (27)"
if [ -f config/donext_dense.yaml ] && [ -f data/donext_dense/traces/runs.csv ]; then
  python 27_risk_map_check.py --skip-donext
else
  python 27_risk_map_check.py
fi

step "3. qualité de l'IA nécessaire pour que les promesses de préavis servent (28)"
python 28_notice_sensitivity.py "${C[@]}"

step "4. tableau de conformité 3GPP (81)"
if [ -f 81_tab_3gpp.py ]; then python 81_tab_3gpp.py "${C[@]}"; else echo "   81_tab_3gpp.py absent : étape sautée"; fi

step "5. figures et tableaux du papier (80)"
python 80_paper_figures.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO" --traj "rwon_bm1_herald_rho$RHO" --rho "$RHO"

step "6. dossier final (84)"
python 84_key_numbers.py "${C[@]}"

step "terminé : envoie-moi $RES/paper_final/key_numbers.md et MANIFEST.md (journal : $LOG)"
