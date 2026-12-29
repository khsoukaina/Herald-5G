#!/usr/bin/env bash
# Banc 09 : dégradations tc/netem sur le GTP-U (N3) seulement.
#   bench/09_netem.sh init                 installe prio + netem + filtre UDP 2152 sur les deux conteneurs
#   bench/09_netem.sh set ul|dl|both "<netem>"   ex. set both "delay 150ms"   (retard PAR SENS)
#   bench/09_netem.sh clear                revient à « delay 0ms » (aucune dégradation)
#   bench/09_netem.sh remove               retire tout
#   bench/09_netem.sh show                 état des files
#   bench/09_netem.sh sbi 5                sensibilité « cœur réparti » : +5 ms en sortie de chaque NF du plan
#                                          de contrôle (nrf amf smf pcf udm udr ausf nssf nef) ; sbi 0 = retrait
# Montant = sortie eth0 du gNB (ueransim) ; descendant = sortie eth0 de l'UPF. N2, PFCP et SBI ne passent
# pas par la file dégradée (filtre sur le port GTP-U), donc seul le plan utilisateur est touché.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

IF="$H_DEGRADATION_IFACE"
PORT="$H_DEGRADATION_GTPU_PORT"
side_container() { case "$1" in ul) echo "$H_DEGRADATION_UL_CONTAINER" ;; dl) echo "$H_DEGRADATION_DL_CONTAINER" ;; esac; }

init_side() {
  local c; c="$(side_container "$1")"
  in_ns "$c" tc qdisc del dev "$IF" root 2>/dev/null || true
  in_ns "$c" tc qdisc add dev "$IF" root handle 1: prio bands 3 priomap 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1
  in_ns "$c" tc qdisc add dev "$IF" parent 1:3 handle 30: netem delay 0ms limit 100000
  in_ns "$c" tc filter add dev "$IF" parent 1:0 protocol ip prio 1 u32 \
    match ip protocol 17 0xff match ip dport "$PORT" 0xffff flowid 1:3
}
set_side() {
  local c; c="$(side_container "$1")"
  # shellcheck disable=SC2086  # les options netem doivent être découpées en mots
  in_ns "$c" tc qdisc change dev "$IF" parent 1:3 handle 30: netem $2 limit 100000
}

netem_main() {
case "${1:-}" in
  init) init_side ul; init_side dl; log "netem prêt sur $IF (GTP-U, port $PORT) : ul=$(side_container ul) dl=$(side_container dl)" ;;
  set)
    [ $# -ge 3 ] || die "usage : $0 set ul|dl|both \"<options netem>\""
    case "$2" in
      ul|dl) set_side "$2" "$3" ;;
      both) set_side ul "$3"; set_side dl "$3" ;;
      *) die "sens inconnu : $2" ;;
    esac ;;
  clear) set_side ul "delay 0ms"; set_side dl "delay 0ms" ;;
  remove)
    for s in ul dl; do in_ns "$(side_container "$s")" tc qdisc del dev "$IF" root 2>/dev/null || true; done ;;
  show)
    for s in ul dl; do echo "== $s ($(side_container "$s"))"; in_ns "$(side_container "$s")" tc -s qdisc show dev "$IF"; done ;;
  sbi)
    ms="${2:?usage : $0 sbi <ms>}"
    for c in nrf amf smf pcf udm udr ausf nssf nef; do
      if [ "$ms" = "0" ]; then in_ns "$c" tc qdisc del dev "$IF" root 2>/dev/null || true
      else in_ns "$c" tc qdisc replace dev "$IF" root netem delay "${ms}ms"; fi
    done
    log "retard SBI par NF du plan de contrôle : ${ms} ms" ;;
  *) die "usage : $0 init|set|clear|remove|show|sbi <ms>" ;;
esac
}

# Exécuté directement : commande ; sourcé (par 10_campaign.sh) : fonctions seulement.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then netem_main "$@"; fi
