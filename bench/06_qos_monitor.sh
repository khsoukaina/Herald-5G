#!/usr/bin/env bash
# Banc 06 : moniteur QoS placé à côté de l'UPF. Il remplace la surveillance QoS que free5GC n'implémente pas
# (ni QOS_MONITORING, ni QOS_NOT_GUARANTEED, ni le chemin direct UPF -> NEF de la Release 19).
#
# - Sondes ICMP toutes les 20 ms, émises DEPUIS l'espace réseau de l'UPF vers l'IP de l'UE : elles traversent
#   le vrai plan utilisateur (gtp5g -> N3 -> gNB UERANSIM -> UE), comme une mesure UPF <-> UE de la 3GPP.
# - Détection : k sondes consécutives au-dessus de f × exigence, pour chaque seuil f (qosmon.awk).
# - Alerte : envoyée au VRAI NEF sur son interface de rappel, avec l'identifiant de corrélation du canal
#   mon-<f> ; le NEF la traite et la relaie à l'AF avec son propre code.
# Laisser tourner dans un terminal pendant toute la campagne. Arrêt : Ctrl+C.
set -euo pipefail

if [ "${1:-}" != "--inner" ]; then
  source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
  [ -f "$H_PATH_CHANNELS" ] || die "canaux inconnus : lancez bench/05_subscribe.sh"
  mode="$(cat "$H_PATH_BENCH_DIR/monitor_netns" 2>/dev/null || echo upf)"
  # shellcheck disable=SC1090
  source "$H_PATH_CHANNELS"
  vars=(
    "UE_IP=$UE_IP" "UE_SUPI=$UE_SUPI" "NEF_CALLBACK=$NEF_CALLBACK"
    "INTERVAL_MS=$H_MONITOR_INTERVAL_MS" "K=$H_MONITOR_CONSECUTIVE" "FRACS=$H_MONITOR_FRACTIONS"
    "REQ_MS=$H_REQUIREMENT_RTT_MS" "PROBE_LOG=$H_PATH_PROBE_LOG" "DET_LOG=$H_PATH_MONITOR_LOG"
    "AWK_FILE=$HERALD_ROOT/bench/qosmon.awk"
  )
  while IFS= read -r line; do vars+=("$line"); done < <(grep '^CORR_MON_' "$H_PATH_CHANNELS")
  log "moniteur QoS ($mode) -> UE $UE_IP, seuils ${H_MONITOR_FRACTIONS} × ${H_REQUIREMENT_RTT_MS} ms, k=$H_MONITOR_CONSECUTIVE"
  log "sondes : $H_PATH_PROBE_LOG ; détections : $H_PATH_MONITOR_LOG"
  if [ "$mode" = upf ]; then
    exec sudo env "${vars[@]}" nsenter -t "$(cpid upf)" -n bash "$0" --inner
  else
    exec sudo env "${vars[@]}" bash "$0" --inner
  fi
fi

# ---------------- partie exécutée en root, dans l'espace réseau choisi ----------------
I_S="$(awk -v m="$INTERVAL_MS" 'BEGIN { printf "%.3f", m / 1000 }')"
echo "# début $(date +%s%N) intervalle_ms=$INTERVAL_MS k=$K seuils=$FRACS exigence_ms=$REQ_MS ue=$UE_IP" >> "$PROBE_LOG"
echo "# début $(date +%s%N)" >> "$DET_LOG"

report() {   # $1 = instant de détection (ns), $2 = fraction
  local t="$1" f="$2" var corr ts body t_send code
  var="CORR_MON_$(echo "$f" | tr '.' '_')"
  corr="${!var:-}"
  [ -n "$corr" ] || { echo "E $t $f canal-inconnu" >> "$DET_LOG"; return; }
  ts="$(date -u -d "@${t:0:${#t}-9}.${t: -9}" +%Y-%m-%dT%H:%M:%S.%NZ)"
  body="{\"notifyCorrelationId\":\"$corr\",\"reportList\":[{\"type\":\"LOSS_OF_CONNECTIVITY\",\"state\":{\"active\":true},\"timeStamp\":\"$ts\",\"supi\":\"$UE_SUPI\"}]}"
  t_send="$(date +%s%N)"
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 -H 'Content-Type: application/json' -d "$body" "$NEF_CALLBACK" || echo 000)"
  echo "S $t $f $t_send $code" >> "$DET_LOG"
}

ping -D -O -n -i "$I_S" "$UE_IP" 2>&1 \
  | gawk -v interval_ms="$INTERVAL_MS" -v k="$K" -v fracs="$FRACS" -v req_ms="$REQ_MS" \
         -v probe_file="$PROBE_LOG" -f "$AWK_FILE" \
  | while read -r kind t f thr; do
      [ "$kind" = "D" ] || continue
      echo "D $t $f $thr" >> "$DET_LOG"
      report "$t" "$f" &
    done
