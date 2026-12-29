#!/usr/bin/env bash
# Banc 03 : démarre l'UE UERANSIM (enregistrement + session PDU), vérifie que des sondes passent
# vraiment par le tunnel GTP-U, mesure le RTT de base, écrit la table IP -> NF et prépare tc/netem.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

running ueransim || die "conteneur ueransim arrêté : bench/01_core_up.sh"

if ! docker exec ueransim pgrep -f nr-ue >/dev/null 2>&1; then
  log "démarrage de l'UE (nr-ue)"
  docker exec -d ueransim sh -c './nr-ue -c ./config/uecfg.yaml > /tmp/nr-ue.log 2>&1'
fi
UE=""
for _ in $(seq 60); do UE="$(ue_ip)"; [ -n "$UE" ] && break; sleep 1; done
if [ -z "$UE" ]; then
  echo "----- journal de l'UE (docker exec ueransim tail -30 /tmp/nr-ue.log) -----" >&2
  docker exec ueransim tail -30 /tmp/nr-ue.log >&2 || true
  die "l'UE n'a pas obtenu d'interface $H_FREE5GC_UE_TUN en 60 s (enregistrement ou session PDU refusés : voir ci-dessus et docker logs amf / smf)"
fi
echo "$UE" > "$H_PATH_BENCH_DIR/ue_ip"
log "UE enregistré, session PDU $H_FREE5GC_UE_TUN = $UE"

# --- où placer le moniteur : dans l'espace réseau de l'UPF (préféré) ou sur la machine ---------
probe_ok() { "$@" ping -c 5 -i 0.2 -W 1 -q "$UE" >/dev/null 2>&1; }
mode=""
if [ "$H_MONITOR_NETNS" = "upf" ] && probe_ok in_ns upf; then
  mode=upf
else
  log "sondes depuis l'UPF impossibles ; essai depuis la machine (route ${UE%.*}.0/16 via l'UPF)"
  sudo ip route replace "$(echo "$UE" | cut -d. -f1-2).0.0/16" via "$(cip upf)"
  probe_ok sudo && mode=host
fi
[ -n "$mode" ] || die "aucune sonde ne revient de l'UE $UE : vérifiez gtp5g (lsmod | grep gtp5g) et docker logs upf"
echo "$mode" > "$H_PATH_BENCH_DIR/monitor_netns"
log "le moniteur QoS émettra depuis : $mode"

# --- preuve que les sondes passent par le tunnel (paquets GTP-U vus sur N3) ----------------------
sudo timeout 6 nsenter -t "$(cpid upf)" -n tcpdump -c 4 -ni "$H_DEGRADATION_IFACE" \
  "udp port $H_DEGRADATION_GTPU_PORT" >/dev/null 2>&1 &
tp=$!
sleep 1
if [ "$mode" = upf ]; then in_ns upf ping -c 4 -i 0.2 -q "$UE" >/dev/null 2>&1 || true
else sudo ping -c 4 -i 0.2 -q "$UE" >/dev/null 2>&1 || true; fi
if wait "$tp"; then log "GTP-U observé sur N3 : les sondes traversent bien le plan utilisateur"
else log "ATTENTION : aucun paquet GTP-U vu pendant les sondes (vérifiez le chemin avant toute mesure)"; fi

# --- RTT de base (sans dégradation) -----------------------------------------------------
if [ "$mode" = upf ]; then out="$(in_ns upf ping -c 100 -i 0.02 -q "$UE" || true)"; else out="$(sudo ping -c 100 -i 0.02 -q "$UE" || true)"; fi
base="$(echo "$out" | awk -F'/' '/rtt|round-trip/ {print $5}')"
echo "${base:-$H_DEGRADATION_BASE_RTT_MS}" > "$H_PATH_BASE_RTT"
log "RTT de base UPF <-> UE : ${base:-inconnu} ms"

# --- table IP -> nom de NF pour l'analyse de la capture -------------------------------------
{
  echo "{"
  for c in nrf amf smf upf pcf udm udr ausf nssf chf nef webui mongodb ueransim; do
    ip="$(cip "$c" || true)"
    [ -n "$ip" ] || continue
    name="$(echo "$c" | tr '[:lower:]' '[:upper:]')"
    [ "$c" = ueransim ] && name=GNB
    [ "$c" = mongodb ] && name=DB
    echo "  \"$ip\": \"$name\","
  done
  echo "  \"${H_FREE5GC_HOST_IP}:${H_NWDAF_LISTEN_PORT}\": \"NWDAF\","
  echo "  \"${H_FREE5GC_HOST_IP}\": \"AF\""
  echo "}"
} > "$H_PATH_NF_IPS"
jq . "$H_PATH_NF_IPS" >/dev/null || die "nf_ips.json invalide"
log "table IP -> NF : $H_PATH_NF_IPS"

"$HERALD_ROOT/bench/09_netem.sh" init
log "terminé. Étape suivante : AF (04) et NWDAF (07) dans deux terminaux, puis bench/05_subscribe.sh"
