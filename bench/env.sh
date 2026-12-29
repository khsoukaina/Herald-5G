#!/usr/bin/env bash
# Variables et fonctions communes du banc HERALD / free5GC. Sourcé par tous les scripts bench/*.sh :
#   source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
# Lit config/herald.yaml (ou $HERALD_CONFIG) une seule fois et exporte des variables H_<SECTION>_<CLE>.

HERALD_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HERALD_ROOT
export HERALD_CONFIG="${HERALD_CONFIG:-$HERALD_ROOT/config/herald.yaml}"
export PYTHONPATH="$HERALD_ROOT${PYTHONPATH:+:$PYTHONPATH}"
if [ -x "$HERALD_ROOT/.venv/bin/python" ]; then PY="$HERALD_ROOT/.venv/bin/python"; else PY="python3"; fi
export PY

_env_out="$("$PY" -m herald.config env free5gc af nwdaf monitor requirement degradation bench replay sbi)" || {
  echo "ERREUR : lecture de $HERALD_CONFIG impossible (avez-vous lancé ./00_setup.sh ?)" >&2
  exit 1
}
eval "$_env_out"
unset _env_out

COMPOSE_DIR="${H_FREE5GC_COMPOSE_DIR/#\~/$HOME}"
export COMPOSE_DIR
mkdir -p "$H_PATH_BENCH_DIR"

# Plus jamais d'arrêt silencieux : toute commande qui fait échouer un script est affichée avec sa ligne.
set -o errtrace
trap 'echo "ERREUR : la commande « $BASH_COMMAND » a échoué (ligne $LINENO de $(basename "$0"))" >&2' ERR

log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { printf 'ERREUR : %s\n' "$*" >&2; exit 1; }
now_ns() { date +%s%N; }

# PID et IP d'un conteneur
cpid() { docker inspect -f '{{.State.Pid}}' "$1" 2>/dev/null || true; }
cip() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$1" 2>/dev/null || true; }
running() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = "true" ]; }

# Lancer une commande dans l'espace réseau d'un conteneur, avec les outils de la machine (tc, ping, curl...)
in_ns() {
  local c="$1" pid
  shift
  pid="$(cpid "$c")"
  [ -n "$pid" ] && [ "$pid" != "0" ] || die "conteneur $c introuvable ou arrêté"
  sudo nsenter -t "$pid" -n "$@"
}

nef_url() { echo "http://$(cip nef):8000"; }
nrf_url() { echo "http://$(cip nrf):8000"; }
af_url() { echo "http://${H_FREE5GC_HOST_IP}:${H_AF_LISTEN_PORT}"; }
nwdaf_url() { echo "http://${H_FREE5GC_HOST_IP}:${H_NWDAF_LISTEN_PORT}"; }

# IP de l'UE (session PDU sur uesimtun0, dans le conteneur ueransim)
ue_ip() {
  { docker exec ueransim ip -4 -o addr show "$H_FREE5GC_UE_TUN" 2>/dev/null || true; } | awk '{print $4}' | cut -d/ -f1
}

# Horodatage RFC 3339 à la nanoseconde (UTC) à partir de nanosecondes epoch
rfc3339_ns() {
  local t="$1"
  date -u -d "@${t:0:${#t}-9}.${t: -9}" +%Y-%m-%dT%H:%M:%S.%NZ
}

# Garder sudo actif pendant une longue campagne (appelé une fois par run_bench.sh)
sudo_keepalive() {
  sudo -v || die "sudo est nécessaire (tc, nsenter, tcpdump)"
  ( while true; do sudo -n true 2>/dev/null; sleep 50; kill -0 "$$" 2>/dev/null || exit; done ) &
  SUDO_KEEPALIVE_PID=$!
  export SUDO_KEEPALIVE_PID
}
