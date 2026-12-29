#!/usr/bin/env bash
# Enchaîne toute la mesure sur le banc free5GC, une fois le cœur démarré (01) et l'abonné créé (02) :
#   UE (03) -> AF (04) + NWDAF (07) en arrière-plan -> abonnements (05) -> moniteur QoS (06) en arrière-plan
#   -> capture (08) -> épisodes (10) -> rejeu des traces (11) -> contrôle de l'alerte native (12)
#   -> arrêt propre -> délais SBI (13) -> bilan (14).
#   bench/run_bench.sh                      tout, valeurs de config/herald.yaml
#   bench/run_bench.sh --quick              essai court (3 répétitions, 1 passage rejoué, 1 contrôle natif)
#   bench/run_bench.sh --reps 20 --profiles step,loss   options transmises à 10_campaign.sh
#   SKIP_REPLAY=1 / SKIP_NATIVE=1 / SKIP_CAMPAIGN=1 bench/run_bench.sh    sauter une étape
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$HERALD_ROOT"

QUICK=0
CAMPAIGN_ARGS=()
for arg in "$@"; do
  if [ "$arg" = "--quick" ]; then QUICK=1; else CAMPAIGN_ARGS+=("$arg"); fi
done
if [ "$QUICK" = 1 ] && [ ${#CAMPAIGN_ARGS[@]} -eq 0 ]; then CAMPAIGN_ARGS=(--reps 3); fi

running nef || die "free5GC n'est pas démarré : bench/01_core_up.sh (puis bench/02_provision_ue.sh)"
sudo_keepalive
OUT="$H_PATH_BENCH_DIR"
PIDS=()

stop_all() {
  # Arrêt « au mieux » : un processus déjà terminé n'est pas une erreur.
  trap - ERR
  set +e
  bench/08_capture.sh stop >/dev/null 2>&1
  sudo pkill -f "06_qos_monitor.sh --inner" 2>/dev/null
  sudo pkill -f "ping -D -O -n -i" 2>/dev/null
  for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done   # le moniteur (sudo) est arrêté par pkill
  pkill -f "bench/04_af_server.py" 2>/dev/null || true
  pkill -f "bench/07_nwdaf.py" 2>/dev/null || true
  bench/09_netem.sh clear >/dev/null 2>&1
  [ -n "${SUDO_KEEPALIVE_PID:-}" ] && kill "$SUDO_KEEPALIVE_PID" 2>/dev/null
  log "processus du banc arrêtés"
}
trap stop_all EXIT INT TERM

bench/03_ue_up.sh

pkill -f "bench/04_af_server.py" 2>/dev/null || true
pkill -f "bench/07_nwdaf.py" 2>/dev/null || true
sleep 1
for port in "$H_AF_LISTEN_PORT" "$H_NWDAF_LISTEN_PORT"; do
  if [ -n "$(ss -ltnH "sport = :$port" 2>/dev/null)" ]; then
    ss -ltnp "sport = :$port" || true
    die "le port $port est encore occupé par un autre programme : arrêtez-le (voir la ligne ci-dessus)"
  fi
done
log "AF HERALD (journal : $OUT/af.out)"
"$PY" bench/04_af_server.py > "$OUT/af.out" 2>&1 &
PIDS+=($!)
if [ -f "$H_PATH_PRED_MODEL" ]; then
  log "NWDAF (journal : $OUT/nwdaf.out)"
  "$PY" bench/07_nwdaf.py > "$OUT/nwdaf.out" 2>&1 &
  PIDS+=($!)
else
  log "pas de modèle ($H_PATH_PRED_MODEL) : NWDAF non lancé (lancez 21 et 22 avant pour le mesurer)"
fi
for _ in $(seq 20); do curl -sf --max-time 1 "$(af_url)/health" >/dev/null && break; sleep 0.5; done
sleep 2
pgrep -f "bench/04_af_server.py" >/dev/null || { tail -n 15 "$OUT/af.out"; die "l'AF s'est arrêté au démarrage : voir $OUT/af.out"; }
if [ -f "$H_PATH_PRED_MODEL" ]; then
  pgrep -f "bench/07_nwdaf.py" >/dev/null || { tail -n 15 "$OUT/nwdaf.out"; die "le NWDAF s'est arrêté au démarrage : voir $OUT/nwdaf.out"; }
fi

bench/05_subscribe.sh

log "moniteur QoS (journal : $OUT/monitor.out)"
bench/06_qos_monitor.sh > "$OUT/monitor.out" 2>&1 &
PIDS+=($!)
sleep 3
[ -s "$H_PATH_PROBE_LOG" ] || die "le moniteur n'écrit aucune sonde : voir $OUT/monitor.out"

if [ "${SKIP_CAPTURE:-0}" != 1 ]; then
  bench/08_capture.sh start
else
  log "capture SBI sautée (SKIP_CAPTURE=1) : on garde $H_PATH_PCAP"
fi
if [ "${SKIP_CAMPAIGN:-0}" != 1 ]; then
  bench/10_campaign.sh "${CAMPAIGN_ARGS[@]}"
else
  log "campagne d'épisodes sautée (SKIP_CAMPAIGN=1)"
fi

if [ "${SKIP_REPLAY:-0}" != 1 ] && [ -f "$H_PATH_PRED_MODEL" ]; then
  nw_ok=0
  for _ in $(seq 20); do
    if grep -q '"model": true' <<< "$(curl -sf --max-time 1 "http://127.0.0.1:${H_NWDAF_LISTEN_PORT}/health" || true)"; then nw_ok=1; break; fi
    sleep 0.5
  done
  if [ "$nw_ok" != 1 ]; then
    tail -n 20 "$OUT/nwdaf.out" || true
    die "le NWDAF ne répond pas ou n'a pas de modèle avant le rejeu : voir $OUT/nwdaf.out"
  fi
  log "NWDAF prêt (modèle chargé) : rejeu des traces"
fi
if [ "${SKIP_REPLAY:-0}" != 1 ] && [ -f "$H_PATH_SAMPLES" ] && [ -f "$H_PATH_PRED_MODEL" ]; then
  if [ "$QUICK" = 1 ]; then "$PY" bench/11_replay_trace.py --runs 1; else "$PY" bench/11_replay_trace.py; fi
else
  log "rejeu des traces sauté (SKIP_REPLAY=1, ou 21/22 pas encore lancés)"
fi

if [ "${SKIP_NATIVE:-0}" != 1 ]; then
  if [ "$QUICK" = 1 ]; then bench/12_native_check.sh --reps 1; else bench/12_native_check.sh; fi
fi

stop_all
trap - EXIT INT TERM
"$PY" bench/13_parse_sbi.py
"$PY" bench/14_bench_summary.py
log "mesure terminée. Suite : ./run_analysis.sh (préavis, vitesses, SUMO, figures)"
