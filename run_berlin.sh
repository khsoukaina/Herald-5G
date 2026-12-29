#!/usr/bin/env bash
# Chaîne HERALD complète sur les traces RÉELLES Berlin V2X, avec contrôle à chaque étape (arrêt si une condition échoue).
#   ./run_berlin.sh              tout : conversion -> 5 modèles -> rejeu free5GC (NWDAF) -> analyse SUMO -> vérification
#   FORCE=1 ./run_berlin.sh      continuer même si une condition de qualité n'est pas remplie
# La campagne d'épisodes (360 épisodes), l'alerte native et la capture SBI déjà mesurées sont GARDÉES.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1
# shellcheck disable=SC1091
source .venv/bin/activate
# shellcheck disable=SC1091
source .env
export HERALD_CONFIG="$PWD/config/berlin.yaml"
FORCE="${FORCE:-0}"
B=data/berlin/bench
LOG="results/berlin/run_berlin_$(date +%Y%m%d-%H%M%S).log"
mkdir -p results/berlin
exec > >(tee -a "$LOG") 2>&1
t0=$(date +%s)
step() { echo; echo "=================== $* ($(( ($(date +%s) - t0) / 60 )) min)"; }
stop() { echo; echo "ARRÊT : $*"; echo "(FORCE=1 ./run_berlin.sh pour continuer malgré tout ; journal : $LOG)"; exit 1; }

step "0. vérifications (configuration $HERALD_CONFIG)"
[ -f data/berlin/raw/cellular_dataframe.parquet ] || stop "data/berlin/raw/cellular_dataframe.parquet absent"
grep -q "passes_covering" 23_berlin_v2x.py || stop "23_berlin_v2x.py n'a pas le correctif du choix de tronçon"
grep -q "NWDAF prêt" bench/run_bench.sh || stop "bench/run_bench.sh n'a pas le correctif NWDAF"
[ "$(python -m herald.config get nwdaf.listen_port)" = 9110 ] || stop "le NWDAF n'est pas sur le port 9110"
python - <<'PY'
from herald.config import load_config
r = load_config()["requirement"]
print(f"   exigence : RTT ≥ {r['rtt_ms']} ms ou débit montant ≤ {r.get('ul_mbps')} Mbit/s")
PY
# correctif « validation trop petite » (sans effet s'il est déjà là)
python - <<'PY'
from pathlib import Path
def edit(path, old, new):
    p = Path(path); s = p.read_text()
    if new in s:
        return
    if old not in s:
        raise SystemExit(f"motif introuvable dans {path}")
    p.write_text(s.replace(old, new, 1)); print(f"   correctif appliqué : {path}")
edit("22_train_predictor.py", '''    is_fit = train & ~is_val
    rows = []''', '''    is_fit = train & ~is_val
    n_val_ev = int(events[events["run_id"].isin(val_runs)].shape[0]) if "run_id" in events else -1
    min_ev = int(pc.get("min_validation_events", 20))
    print(f"validation : {len(val_runs)} passage(s), {n_val_ev} dégradation(s)")
    if 0 <= n_val_ev < min_ev:
        print(f"ATTENTION : moins de {min_ev} dégradations en validation : le choix du modèle n'est PAS fiable "
              "(plus de passages nécessaires)")
    rows = []''')
edit("22_train_predictor.py", '''               "fit_s": t_fit, "infer_ms": float(np.median(lat))}''',
     '''               "fit_s": t_fit, "infer_ms": float(np.median(lat)), "val_events": n_val_ev}''')
edit("70_check_e2e.py", '''            check("2. comparaison des modèles", "OK" if not miss and ok_inf else "À VOIR",''',
     '''            nve = int(w["val_events"]) if "val_events" in w and pd.notna(w["val_events"]) else -1
            if 0 <= nve < int(pc.get("min_validation_events", 20)):
                check("2a. taille de la validation", "À VOIR",
                      f"{nve} dégradation(s) en validation : choix du modèle non fiable, il faut plus de passages")
            check("2. comparaison des modèles", "OK" if not miss and ok_inf else "À VOIR",''')
edit("70_check_e2e.py", '''              f"prédictive@{th:g} : {len(pred)} dégradations, médiane {pred['notice_s'].median():+.1f} s, "''',
     '''              f"prédictive@{th:g} : {len(pred)} dégradations, prévenues {(pred['notice_s'] > -1e8).mean():.0%}, "
              f"médiane des prévenues {pred.loc[pred['notice_s'] > -1e8, 'notice_s'].median():+.1f} s, "''')
PY
python -m py_compile 22_train_predictor.py 70_check_e2e.py
echo "   OK"

step "1. conversion des traces Berlin V2X"
python 23_berlin_v2x.py convert --config config/berlin.yaml --qos both --auto-window 3 --min-passes 36
python - <<'PY' || [ "$FORCE" = 1 ] || stop "conversion insuffisante (voir ci-dessus)"
import json, sys
s = json.load(open("data/berlin/raw/berlin_summary.json"))
bad = False
for f, v in s["files"].items():
    ok = v["passages"] >= 15 and v["ul_filled_pct"] > 0
    print(f"   {f} : {v['passages']} passages, débit montant présent sur {v['ul_filled_pct']} % des points -> {'OK' if ok else 'INSUFFISANT'}")
    bad |= not ok
sys.exit(1 if bad else 0)
PY

step "2. traces et comparaison des 5 modèles (validation sur passages réels)"
python 21_prepare_traces.py
python 22_train_predictor.py
python - <<'PY' || [ "$FORCE" = 1 ] || stop "validation trop petite : le choix du modèle ne serait pas fiable"
import sys, pandas as pd
from herald.config import load_config, paths
P = paths(load_config())
t = pd.read_csv(P["tables_dir"] / "model_selection.csv")
n = int(t["val_events"].iloc[0]) if "val_events" in t else -1
print(f"   dégradations en validation : {n} (20 au moins)")
sys.exit(0 if n >= 20 else 1)
PY

if [ "${REUSE_CAMPAIGN:-0}" = 1 ]; then
  step "3. rejeu seul dans free5GC avec le NWDAF (épisodes, alerte native et capture SBI gardés)"
  OLD="$B/rejeu_ancien_$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$OLD"
  for f in replay_runs.csv replay_steps.jsonl nwdaf_alarms.jsonl; do
    if [ -f "$B/$f" ]; then mv "$B/$f" "$OLD/"; fi
  done
  echo "   ancien rejeu rangé dans $OLD"
  SKIP_ARGS=(SKIP_CAMPAIGN=1 SKIP_NATIVE=1 SKIP_CAPTURE=1)
else
  step "3. banc free5GC complet : 360 épisodes, rejeu avec le NWDAF, alerte native (environ 3 h 30)"
  if [ -d "$B" ]; then
    OLD="$B.ancien-$(date +%Y%m%d-%H%M%S)"
    mv "$B" "$OLD"; mkdir -p "$B"
    for keep in compose_file built_ref; do if [ -f "$OLD/$keep" ]; then cp "$OLD/$keep" "$B/"; fi; done
    echo "   mesures précédentes archivées : $OLD"
  fi
  SKIP_ARGS=()
fi
if [ "$(docker inspect -f '{{.State.Running}}' nef 2>/dev/null)" != "true" ]; then bench/01_core_up.sh; fi
bench/02_provision_ue.sh
env ${SKIP_ARGS[@]+"${SKIP_ARGS[@]}"} bench/run_bench.sh --reps 30 --profiles step,ramp,loss
n_alarms=0
if [ -f "$B/nwdaf_alarms.jsonl" ]; then n_alarms=$(wc -l < "$B/nwdaf_alarms.jsonl"); fi
echo "   alertes NWDAF enregistrées : $n_alarms"
[ "$n_alarms" -gt 0 ] || [ "$FORCE" = 1 ] || stop "aucune alerte NWDAF pendant le rejeu (voir $B/nwdaf.out)"

step "4. préavis, vitesses, SUMO, benchmark, efficacité égale, vérification"
FROM=analysis ./run_e2e.sh --config config/berlin.yaml

step "terminé"
echo "   comparaison des modèles : results/berlin/tables/model_selection.csv et figures/fig_model_selection.png"
echo "   efficacité égale        : results/berlin/tables/iso_efficiency.csv et figures/fig_iso_frontier.png"
echo "   vérification            : results/berlin/tables/e2e_check.csv"
echo "   journal complet         : $LOG"
echo "   ensuite (6 à 8 h)       : HERALD_CONFIG=\$PWD/config/berlin.yaml python 61_sensitivity.py --seeds 1 2"
