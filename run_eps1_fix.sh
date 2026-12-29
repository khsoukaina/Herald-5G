#!/usr/bin/env bash
# Après le correctif ε = 1 -> v_max (/tmp/p_eps1.py) : ne refait que les simulations dont la table de vitesse a changé.
#   ./run_eps1_fix.sh            (Berlin seulement : DoNext n'a pas encore tourné, il prendra le correctif d'office)
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1
DS=berlin
CFG="config/$DS.yaml"
C=(--config "$CFG")
S=(--rewarn on --brake-margin 1)
step() { echo; echo "=================== $* ($(( SECONDS / 60 )) min)"; }
grep -q "eps1_free" herald/speed.py || { echo "ARRÊT : correctif ε = 1 absent (/tmp/p_eps1.py)"; exit 1; }

step "1. quelles tables de vitesse changent avec le correctif ? (ancien et nouveau calcul, tous les ρ)"
python - "$CFG" <<'PY'
import copy
import sys
from pathlib import Path
import numpy as np
import pandas as pd
from herald.config import load_config, paths, read_json
from herald.speed import build_speed_table
cfg = load_config(sys.argv[1])
P = paths(cfg)
seg = pd.read_csv(P["segments"])
notice = pd.read_parquet(P["notice"])
T_c = float(read_json(P["persistence"])["T_c_s"])
redo, tabs = [], {}
for pol in cfg["iso"]["tuned"]:
    changed = []
    for rho in cfg["iso"]["rhos"]:
        v = {}
        for flag in (False, True):
            c = copy.deepcopy(cfg)
            c["herald"]["eps1_free"] = flag
            v[flag] = build_speed_table(c, pol, seg, notice, T_c, rho=rho)["v_cap"].to_numpy(float)
        tabs[(pol, rho)] = v[True]
        if not np.allclose(v[False], v[True]):
            changed.append(f"{rho:g}")
    print(f"   {pol:22s} table modifiée pour {len(changed)} ρ sur {len(cfg['iso']['rhos'])}"
          + (f" ({', '.join(changed)})" if changed else ""))
    if changed:
        redo.append(pol)
same = sum(np.allclose(tabs[("B6_herald_ia", r)], tabs[("B6r_herald_sans_ia", r)]) for r in cfg["iso"]["rhos"]) \
    if ("B6r_herald_sans_ia", cfg["iso"]["rhos"][0]) in tabs else 0
print(f"   tables HERALD avec IA et sans IA identiques pour {same} ρ sur {len(cfg['iso']['rhos'])} "
      "(si oui : l'IA n'agit qu'en route, par ses alertes, pas sur la table)")
Path("/tmp/eps1_redo.txt").write_text(" ".join(redo))
PY
REDO="$(cat /tmp/eps1_redo.txt)"
echo "   à refaire : ${REDO:-rien}"

ISO="$(python -m herald.config get project.results_dir --config "$CFG" 2>/dev/null || true)"
[ -n "$ISO" ] || ISO="results/$DS"
for pol in $REDO; do
  n=$(ls "$ISO"/iso/"${pol}"_s*.json 2>/dev/null | wc -l)
  rm -f "$ISO"/iso/"${pol}"_s*.json
  echo "   $pol : $n run(s) supprimés"
done

if [[ " $REDO " == *" B6_herald_ia "* ]]; then
  step "2. HERALD lui-même a changé : 62, puis scénarios, moniteur, trajectoires et figures (run_after_fix.sh)"
  rm -f "$ISO/tables/rho_operating.txt"
  ./run_after_fix.sh
else
  step "2. HERALD inchangé : seules les ablations sont refaites (62 --reprendre)"
  HERALD_CONFIG="$PWD/$CFG" python 62_iso_efficiency.py "${C[@]}" "${S[@]}" --reprendre
  RHO=$(cat "$ISO/tables/rho_operating.txt")
  HERALD_CONFIG="$PWD/$CFG" python 80_paper_figures.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO" \
    --traj "rwon_bm1_herald_rho$RHO" --rho "$RHO"
fi
step "terminé : envoie la sortie (tableau « Budget : ... » de 62, avec les lignes B6r et B6u)"
