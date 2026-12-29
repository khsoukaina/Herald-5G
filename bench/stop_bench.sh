#!/usr/bin/env bash
# Arrête tout ce que le banc a lancé (moniteur, capture, AF, NWDAF, charge) et retire les dégradations.
# Le cœur free5GC reste démarré ; pour l'arrêter : bench/01_core_up.sh down
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
trap - ERR   # arrêt au mieux : rien à signaler si un processus est déjà arrêté
"$HERALD_ROOT/bench/08_capture.sh" stop
sudo pkill -f "06_qos_monitor.sh --inner" || true
sudo pkill -f "ping -D -O -n -i" || true
pkill -f "bench/04_af_server.py" || true
pkill -f "bench/07_nwdaf.py" || true
pkill -f "bench/nef_load.sh" || true
pkill -f "bench/11_replay_trace.py" || true
"$HERALD_ROOT/bench/09_netem.sh" clear 2>/dev/null || true
log "banc arrêté (cœur free5GC toujours en marche)"
