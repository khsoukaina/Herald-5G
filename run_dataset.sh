#!/usr/bin/env bash
# Chaîne HERALD COMPLÈTE sur un autre jeu de traces (DoNext 5G par défaut), avec EXACTEMENT les mêmes réglages que
# Berlin V2X (config/<jeu>.yaml hérite de berlin.yaml) : mêmes exigences, mêmes 5 modèles, même loi de vitesse,
# mêmes politiques et ablations, même budget de temps de tour. Une seule chaîne, deux jeux : pas de résultats rivaux.
#   DATASET=donext ./run_dataset.sh                 tout (≈ 5 à 7 h ; le rejeu sur le banc est en temps réel)
#   FROM=bench|check|sumo|figures DATASET=donext ./run_dataset.sh     reprendre à une étape
#   FORCE=1 ...                                      continuer même si une vérification échoue
# Prérequis : python 25_donext.py inspect, puis convert (écrit config/donext.yaml) ; banc Berlin déjà mesuré
# (la campagne d'épisodes, l'alerte native et la capture SBI ne dépendent pas des traces : elles sont reprises).
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1
# shellcheck disable=SC1091
source .venv/bin/activate
# shellcheck disable=SC1091
source .env
DS="${DATASET:-donext}"
CFG="config/$DS.yaml"
[ -f "$CFG" ] || { echo "ARRÊT : $CFG absent (python 25_donext.py convert)"; exit 1; }
export HERALD_CONFIG="$PWD/$CFG"
C=(--config "$CFG")
S=(--rewarn on --brake-margin 1)
DATA="$(python -m herald.config get project.data_dir)"
RES="$(python -m herald.config get project.results_dir)"
B="$DATA/bench"
T="$RES/tables"
export T
FROM="${FROM:-traces}"
FORCE="${FORCE:-0}"
BUDGET="${BUDGET:-10}"
SEEDS=(1 2 3 4 5 6 7 8 9 10)
mkdir -p "$RES" "$T"
LOG="$RES/run_dataset_$(date +%Y%m%d-%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1
t0=$(date +%s)
step() { echo; echo "=================== $* ($(( ($(date +%s) - t0) / 60 )) min)"; }
stop() { echo; echo "ARRÊT : $*"; echo "(FORCE=1 pour continuer ; journal : $LOG)"; exit 1; }
check() { "$@" || [ "$FORCE" = 1 ] || stop "vérification échouée : $*"; }

step "0. vérifications ($DS : $CFG -> $DATA, $RES)"
grep -q "prev_end" 22_train_predictor.py         || stop "22 sans le correctif d'attribution des alertes"
grep -q "event_def" bench/14_bench_summary.py    || stop "14 sans le correctif des dégradations alignées"
grep -q "sprt_no_promise" herald/sim.py          || stop "moniteur sans correctif (/tmp/p_mon2.py)"
grep -q -- "--reprendre" 62_iso_efficiency.py    || stop "62 sans --reprendre (/tmp/p_mon2.py)"
grep -q "def fig7_ablation" 80_paper_figures.py  || stop "80 sans l'ablation (/tmp/p_abl.py)"
grep -q -- "--avec-herald" 64_trajectories.py    || stop "64 sans --avec-herald (/tmp/p_viz.py)"
grep -q "ranUeThrouThd" bench/07_nwdaf.py        || stop "NWDAF sans le correctif TS 29.520 (/tmp/p_nwdaf.py)"
[ "$(python -m herald.config get nwdaf.listen_port)" = 9110 ] || stop "le NWDAF n'est pas sur le port 9110"
python - <<'PY'
from herald.config import load_config
c = load_config()
r = c["requirement"]
print(f"   exigence : RTT ≥ {r['rtt_ms']} ms ou débit montant ≤ {r.get('ul_mbps')} Mbit/s ; "
      f"horizon {c['predictor']['horizon_s']} s ; politiques réglées : {c['iso']['tuned']}")
print(f"   traces : {c['traces']['files']}")
PY

if [ "$FROM" = traces ]; then
  step "1. traces et comparaison des 5 modèles (validation sur passages réels)"
  python 21_prepare_traces.py
  python 22_train_predictor.py
  check python - <<'PY'
import sys
import pandas as pd
from herald.config import load_config, paths
P = paths(load_config())
ev = pd.read_parquet(P["events"])
t = pd.read_csv(P["tables_dir"] / "model_selection.csv")
n = int(t["val_events"].iloc[0]) if "val_events" in t else -1
print(f"   dégradations : {len(ev)} au total, {n} en validation (20 au moins)")
sys.exit(0 if n >= 20 and len(ev) >= 50 else 1)
PY
  FROM=bench
fi

if [ "$FROM" = bench ]; then
  step "2. banc : campagne d'épisodes reprise de Berlin (indépendante des traces), rejeu des traces $DS avec le NWDAF"
  if [ ! -f "$B/episodes.csv" ]; then
    [ -f data/berlin/bench/episodes.csv ] || stop "pas de campagne Berlin à reprendre (data/berlin/bench/episodes.csv)"
    mkdir -p "$B"
    cp -a data/berlin/bench/. "$B/"
    rm -rf "$B"/rejeu_ancien_* 2>/dev/null || true
    echo "   campagne reprise de data/berlin/bench (épisodes, alerte native, capture SBI)"
  fi
  OLD="$B/rejeu_ancien_$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$OLD"
  for f in replay_runs.csv replay_steps.jsonl nwdaf_alarms.jsonl; do
    if [ -f "$B/$f" ]; then mv "$B/$f" "$OLD/"; fi
  done
  python 30_compose_notice.py
  python 31_speed_tables.py
  python 40_build_sumo_line.py
  if [ "$(docker inspect -f '{{.State.Running}}' nef 2>/dev/null)" != "true" ]; then bench/01_core_up.sh; fi
  bench/02_provision_ue.sh
  SKIP_CAMPAIGN=1 SKIP_NATIVE=1 SKIP_CAPTURE=1 bench/run_bench.sh --reps 30 --profiles step,ramp,loss
  n_alarms=0
  if [ -f "$B/nwdaf_alarms.jsonl" ]; then n_alarms=$(wc -l < "$B/nwdaf_alarms.jsonl"); fi
  echo "   alertes NWDAF enregistrées : $n_alarms"
  [ "$n_alarms" -gt 0 ] || [ "$FORCE" = 1 ] || stop "aucune alerte NWDAF pendant le rejeu (voir $B/nwdaf.out)"
  FROM=check
fi

if [ "$FROM" = check ]; then
  step "3. le NWDAF du banc reproduit-il le calcul hors ligne ? (69, 66)"
  python 69_nwdaf_replica.py "${C[@]}"
  python 66_compare_notice.py "${C[@]}"
  check python - <<'PY'
import os
import sys
import numpy as np
import pandas as pd
s = pd.read_csv(os.path.join(os.environ["T"], "notice_offline_vs_bench_summary.csv"))
r = s[s["source"] == "predictive"]
if r.empty:
    sys.exit("pas de comparaison pour le NWDAF")
e = float(r["ecart_median_s"].iloc[0])
a_off, a_b = float(r["assez_tot_hors_ligne"].iloc[0]), float(r["assez_tot_banc"].iloc[0])
print(f"   NWDAF : écart médian banc - hors ligne {e:+.2f} s ; assez tôt {a_off:.0%} hors ligne, {a_b:.0%} sur le banc")
ok = np.isfinite(e) and abs(e) <= 0.5 and abs(a_off - a_b) <= 0.10
print("   cohérent" if ok else "   INCOHÉRENT : ne pas utiliser les préavis hors ligne dans SUMO")
sys.exit(0 if ok else 1)
PY
  FROM=sumo
fi

if [ "$FROM" = sumo ]; then
  step "4. sécurité à efficacité égale (62), avec les 2 ablations de HERALD"
  python 62_iso_efficiency.py "${C[@]}" "${S[@]}" --reprendre
  RHO=$(python - "$BUDGET" <<'PY'
import os
import sys
import pandas as pd
b = float(sys.argv[1])
t = pd.read_csv(os.path.join(os.environ["T"], "iso_efficiency.csv"))
r = t[(t["policy"] == "B6_herald_ia") & (t["budget_pct"] == b) & t["in_budget"]]
print(f"{float(r['param'].iloc[0]):g}" if len(r) else "")
PY
)
  [ -n "$RHO" ] || stop "aucun ρ de HERALD dans le budget de +$BUDGET % (voir $T/iso_efficiency.csv)"
  echo "$RHO" > "$T/rho_operating.txt"
  echo "   ρ de fonctionnement (budget +$BUDGET %) : $RHO"

  step "5. scénarios (63) au ρ retenu : préavis du modèle, préavis du banc, horaires réels"
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}"
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}" --notice bench
  ABS=$(python - <<'PY'
import json
from pathlib import Path
from herald.config import load_config, resolve
j = resolve(load_config()["project"]["data_dir"]) / "raw" / "donext_summary.json"
print("yes" if not j.exists() or json.loads(j.read_text()).get("time_kind") == "epoch" else "no")
PY
)
  if [ "$ABS" = yes ]; then
    python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}" --notice bench --schedule passes
  else
    echo "   variante « horaires réels » sautée : les traces n'ont pas de date absolue (écarts entre passages inconnus)"
  fi

  step "6. moniteur de contrat (67) au ρ retenu et à ρ = 0,5"
  python 67_monitor_check.py "${C[@]}" "${S[@]}" --policy B6_herald_ia --rho "$RHO"
  python 67_monitor_check.py "${C[@]}" "${S[@]}" --policy B6_herald_ia --rho 0.5

  step "7. trajectoires (64) et incertitudes (68)"
  python 64_trajectories.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO"
  python 68_uncertainty.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO"
  FROM=figures
fi

if [ "$FROM" = figures ]; then
  step "8. figures et tableaux du papier (80, 81), comparaison des jeux (82)"
  RHO=$(cat "$T/rho_operating.txt")
  python 80_paper_figures.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO" --traj "rwon_bm1_herald_rho$RHO" --rho "$RHO"
  python 81_tab_3gpp.py "${C[@]}"
  python 82_cross_dataset.py --configs config/berlin.yaml "$CFG"
fi

step "terminé"
echo "   figures : $RES/figures/paper/   tableaux : $T/paper/   comparaison des jeux : results/cross/tab_datasets.tex"
echo "   journal : $LOG"
