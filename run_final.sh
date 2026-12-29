#!/usr/bin/env bash
# Chaîne FINALE HERALD (après le correctif d'attribution des alertes) : rejeu free5GC avec le nouveau θ*,
# vérification banc = hors ligne, efficacité égale, scénarios, moniteur, incertitudes, figures du papier.
# Suppose que 22, 30 et 31 viennent d'être relancés (modèle et préavis à jour).
#   ./run_final.sh                  tout (environ 4 à 6 h : rejeu ~1 h, puis ~300 simulations SUMO)
#   FROM=sumo ./run_final.sh        sauter le rejeu sur le banc (déjà fait)
#   FROM=figures ./run_final.sh     refaire seulement les figures et tableaux du papier
#   BUDGET=25 ./run_final.sh        budget de temps de tour pour choisir le ρ de HERALD (défaut : 10 %)
#   FORCE=1 ./run_final.sh          continuer même si une vérification échoue
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1
# shellcheck disable=SC1091
source .venv/bin/activate
# shellcheck disable=SC1091
source .env
export HERALD_CONFIG="$PWD/config/berlin.yaml"
C=(--config config/berlin.yaml)
S=(--rewarn on --brake-margin 1)
FROM="${FROM:-bench}"
FORCE="${FORCE:-0}"
BUDGET="${BUDGET:-10}"
SEEDS=(1 2 3 4 5 6 7 8 9 10)
B=data/berlin/bench
T=results/berlin/tables
LOG="results/berlin/run_final_$(date +%Y%m%d-%H%M%S).log"
mkdir -p results/berlin
exec > >(tee -a "$LOG") 2>&1
t0=$(date +%s)
step() { echo; echo "=================== $* ($(( ($(date +%s) - t0) / 60 )) min)"; }
stop() { echo; echo "ARRÊT : $*"; echo "(FORCE=1 ./run_final.sh pour continuer ; journal : $LOG)"; exit 1; }
check() { "$@" || [ "$FORCE" = 1 ] || stop "vérification échouée : $*"; }

step "0. vérifications"
grep -q "prev_end" 22_train_predictor.py   || stop "22 sans le correctif d'attribution des alertes"
grep -q "prev_end" 30_compose_notice.py    || stop "30 sans le correctif d'attribution des alertes"
grep -q "event_def" bench/14_bench_summary.py || stop "14 sans le correctif des dégradations alignées"
grep -q "sprt_tests" herald/sim.py         || stop "sim sans le correctif du moniteur"
grep -q "def run_files" herald/trace_inputs.py || stop "trace_inputs sans le correctif des opérateurs"
grep -q '"--rho"' 63_bench3.py             || stop "63 sans l'option --rho"
[ -f 80_paper_figures.py ]                 || stop "80_paper_figures.py absent"
[ "$(python -m herald.config get nwdaf.listen_port)" = 9110 ] || stop "le NWDAF n'est pas sur le port 9110"
python - <<'PY'
import json
from herald.config import load_config, paths
P = paths(load_config())
m = json.load(open(P["pred_metrics"]))
print(f"   modèle {m.get('model', '?')}, θ* = {m.get('theta_at_budget_validation')} (doit être celui du dernier 22)")
PY

if [ "$FROM" = bench ]; then
  step "1. rejeu de 10 passages de test dans free5GC avec le NWDAF (nouveau θ*)"
  python - <<'PY'
from pathlib import Path
import yaml
p = Path("config/berlin.yaml")
c = yaml.safe_load(p.read_text()) or {}
if int((c.get("replay") or {}).get("runs", 0)) < 10:
    with open(p, "a", encoding="utf-8") as f:
        f.write("\n# run_final.sh : plus de passages rejoués pour des chiffres du banc plus solides\nreplay:\n  runs: 10\n")
    print("   config/berlin.yaml : replay.runs = 10")
PY
  OLD="$B/rejeu_ancien_$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$OLD"
  for f in replay_runs.csv replay_steps.jsonl nwdaf_alarms.jsonl; do
    if [ -f "$B/$f" ]; then mv "$B/$f" "$OLD/"; fi
  done
  echo "   ancien rejeu rangé dans $OLD"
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
  step "2. le NWDAF du banc reproduit-il le calcul hors ligne ? (69, puis 66)"
  python 69_nwdaf_replica.py "${C[@]}"
  python 66_compare_notice.py "${C[@]}"
  check python - <<'PY'
import sys
import numpy as np
import pandas as pd
s = pd.read_csv("results/berlin/tables/notice_offline_vs_bench_summary.csv")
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
  step "3. sécurité à efficacité égale (62) : B0, règle de latence, NEF + IA, loi HERALD"
  python 62_iso_efficiency.py "${C[@]}" "${S[@]}"
  RHO=$(python - "$BUDGET" <<'PY'
import sys
import pandas as pd
b = float(sys.argv[1])
t = pd.read_csv("results/berlin/tables/iso_efficiency.csv")
r = t[(t["policy"] == "B6_herald_ia") & (t["budget_pct"] == b) & t["in_budget"]]
print(f"{float(r['param'].iloc[0]):g}" if len(r) else "")
PY
)
  [ -n "$RHO" ] || stop "aucun ρ de HERALD ne tient dans le budget de +$BUDGET % (voir $T/iso_efficiency.csv)"
  echo "   ρ de fonctionnement retenu (budget +$BUDGET %) : $RHO"
  echo "$RHO" > "$T/rho_operating.txt"

  step "4. scénarios (63) au ρ retenu : principal (préavis hors ligne validés), puis préavis du banc, puis vrais passages"
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}"
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}" --notice bench
  python 63_bench3.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO" --seeds "${SEEDS[@]}" --notice bench --schedule passes

  step "5. moniteur de contrat au ρ retenu (67)"
  python 67_monitor_check.py "${C[@]}" "${S[@]}" --policy B6_herald_ia --rho "$RHO"

  step "6. trajectoires (64) et incertitudes (68)"
  python 64_trajectories.py "${C[@]}" "${S[@]}" --avec-herald --rho "$RHO"
  python 68_uncertainty.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO"
  FROM=figures
fi

if [ "$FROM" = figures ]; then
  step "7. figures et tableaux du papier (80)"
  RHO=$(cat "$T/rho_operating.txt" 2>/dev/null || echo "")
  [ -n "$RHO" ] || stop "ρ de fonctionnement inconnu : lancez d'abord FROM=sumo ./run_final.sh"
  python 80_paper_figures.py "${C[@]}" --bench3 "rwon_bm1_herald_rho$RHO" --traj "rwon_bm1_herald_rho$RHO" --rho "$RHO"
fi

step "terminé"
echo "   figures (PDF pour LaTeX) : results/berlin/figures/paper/"
echo "   tableaux LaTeX           : results/berlin/tables/paper/"
echo "   journal                  : $LOG"
