#!/usr/bin/env bash
# Banc 10 : campagne d'épisodes. Pour chaque charge du NEF, répète chaque profil de dégradation :
#   état sain (baseline_s) -> dégradation tc/netem sur le GTP-U -> maintien -> retour -> récupération.
# L'instant de chaque modification est noté (horloge de la machine, la même que celle de l'AF et du moniteur).
#   bench/10_campaign.sh                          campagne complète (config bench.*)
#   bench/10_campaign.sh --reps 5 --profiles step essai court
#   bench/10_campaign.sh --loads idle             une seule charge
# Le moniteur (06), l'AF (04) et, si possible, le NWDAF (07) doivent tourner. Ctrl+C : arrêt propre.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/09_netem.sh"

REPS="$H_BENCH_REPETITIONS"
PROFILES="$H_DEGRADATION_PROFILES_KEYS"
LOADS="$H_BENCH_LOADS_KEYS"
while [ $# -gt 0 ]; do
  case "$1" in
    --reps) REPS="$2"; shift 2 ;;
    --profiles) PROFILES="$(echo "$2" | tr ',' ' ')"; shift 2 ;;
    --loads) LOADS="$(echo "$2" | tr ',' ' ')"; shift 2 ;;
    *) die "option inconnue : $1" ;;
  esac
done

EP="$H_PATH_EPISODES"
[ -f "$EP" ] || echo "episode_id,load,profile,rep,t_start_ns,t_apply_ns,t_end_ns" > "$EP"
next_id=$(( $(tail -n +2 "$EP" | wc -l) + 1 ))
LOAD_PID=""

cleanup() {
  [ -n "$LOAD_PID" ] && kill -- -"$LOAD_PID" 2>/dev/null || true
  netem_main clear || true
  log "campagne arrêtée ; netem remis à zéro"
}
trap cleanup EXIT INT TERM

key_of() { echo "$1" | tr '[:lower:]' '[:upper:]' | tr -c 'A-Z0-9\n' '_'; }
spec_of() { local v; v="H_DEGRADATION_PROFILES_$(key_of "$1")"; echo "${!v:-}"; }
load_cmd() { local v; v="H_BENCH_LOADS_$(key_of "$1")"; echo "${!v:-}"; }

# Joue un profil « <type> clé=valeur ... ». Écrit t_apply (première modification) dans la variable T_APPLY.
play() {
  local kind rest kv
  read -r kind rest <<< "$1"
  declare -A p=()
  for kv in $rest; do p[${kv%%=*}]="${kv#*=}"; done
  case "$kind" in
    step)
      T_APPLY="$(now_ns)"; set_side ul "delay ${p[delay]}ms"; set_side dl "delay ${p[delay]}ms"
      sleep "${p[hold]}" ;;
    ramp)
      local i d n="${p[steps]}" dt
      dt="$(awk -v o="${p[over]}" -v n="$n" 'BEGIN { printf "%.3f", o / n }')"
      T_APPLY="$(now_ns)"
      for i in $(seq 1 "$n"); do
        d="$(awk -v a="${p[from]}" -v b="${p[to]}" -v i="$i" -v n="$n" 'BEGIN { printf "%.0f", a + (b - a) * i / n }')"
        set_side ul "delay ${d}ms"; set_side dl "delay ${d}ms"
        sleep "$dt"
      done
      sleep "${p[hold]}" ;;
    rate)
      T_APPLY="$(now_ns)"; set_side ul "delay 0ms rate ${p[ul]}"
      sleep "${p[hold]}" ;;
    loss)
      T_APPLY="$(now_ns)"; set_side ul "loss ${p[pct]}%"; set_side dl "loss ${p[pct]}%"
      sleep "${p[hold]}" ;;
    *) die "type de profil inconnu : $kind" ;;
  esac
}

for load in $LOADS; do
  cmd="$(load_cmd "$load")"
  if [ -n "$cmd" ]; then
    log "charge $load : $cmd"
    (cd "$HERALD_ROOT" && exec setsid bash -c "$cmd") &
    LOAD_PID=$!
    sleep 5
  else
    log "charge $load : aucune"
  fi
  for rep in $(seq 1 "$REPS"); do
    for prof in $PROFILES; do
      spec="$(spec_of "$prof")"
      [ -n "$spec" ] || die "profil inconnu : $prof"
      netem_main clear
      t_start="$(now_ns)"
      sleep "$H_BENCH_BASELINE_S"
      T_APPLY=""
      play "$spec"
      t_end="$(now_ns)"
      netem_main clear
      echo "$next_id,$load,$prof,$rep,$t_start,$T_APPLY,$t_end" >> "$EP"
      log "épisode $next_id ($load / $prof / $rep/$REPS)"
      next_id=$((next_id + 1))
      sleep "$H_BENCH_RECOVERY_S"
    done
  done
  if [ -n "$LOAD_PID" ]; then
    kill -- -"$LOAD_PID" 2>/dev/null || true
    wait "$LOAD_PID" 2>/dev/null || true
    LOAD_PID=""
  fi
done
log "campagne terminée : $EP"
