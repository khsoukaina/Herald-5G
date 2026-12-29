#!/usr/bin/env bash
# Banc 05 : abonnements de l'AF au vrai NEF de free5GC (API Monitoring Event, TS 29.122) et au NWDAF.
#
# Canaux créés (un abonnement LOSS_OF_CONNECTIVITY chacun, même UE, destination différente sur l'AF) :
#   native      l'alerte native : AMF -> NEF -> AF. free5GC v4.3.1 accepte l'abonnement mais l'AMF n'émet
#               jamais l'événement ; 12_native_check.sh le vérifie.
#   mon-<f>     porteurs des alertes du moniteur QoS (un par seuil f) : moniteur -> vrai NEF -> AF
#   nwdaf       porteur des alertes du NWDAF : NWDAF -> vrai NEF -> AF
# Le moniteur et le NWDAF jouent le rôle de la source d'événement absente : ils postent sur l'interface de
# rappel du NEF (nnef-callback /notification/amf-event) ; tout ce qui suit (traitement NEF, envoi à l'AF) est
# le code réel du NEF. Il faut pour cela l'identifiant de corrélation que le NEF a choisi pour chaque canal :
# ce script le retrouve en envoyant une notification témoin (horodatée 2000-01-01, ignorée par l'analyse).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

NEF="$(nef_url)"
AF="$(af_url)"
AFID="$H_AF_AF_ID"
SUPI="$H_FREE5GC_UE_SUPI"
SUBS="$H_PATH_SUBSCRIPTIONS"
SENTINEL="2000-01-01T00:00:00Z"

curl -sf --max-time 3 "$AF/health" >/dev/null || die "l'AF ne répond pas sur $AF : lancez python bench/04_af_server.py"
[ -n "$(cip nef)" ] || die "NEF introuvable"

# --- 0. repartir propre : supprimer les anciens abonnements de cet AF ------------------------------
old="$(curl -s --max-time 5 "$NEF/3gpp-monitoring-event/v1/$AFID/subscriptions" || true)"
if echo "$old" | jq -e 'type == "array"' >/dev/null 2>&1; then
  for self in $(echo "$old" | jq -r '.[].self // empty'); do
    curl -s -o /dev/null -X DELETE --max-time 5 "$self" || true
  done
fi

# --- 1. abonnements ------------------------------------------------------------------------
channels="native"
for f in $H_MONITOR_FRACTIONS; do channels="$channels mon-$f"; done
channels="$channels nwdaf"
expire="$(date -u -d '+2 days' +%Y-%m-%dT%H:%M:%SZ)"

for ch in $channels; do
  body="$(jq -n --arg m "$H_FREE5GC_UE_MSISDN" --arg d "$AF/notify/$ch" --arg e "$expire" \
    '{msisdn: $m, notificationDestination: $d, monitoringType: "LOSS_OF_CONNECTIVITY", monitorExpireTime: $e}')"
  t0="$(now_ns)"
  resp="$(curl -s -D /tmp/herald_hdr -w '\n%{http_code} %{time_total}' --max-time 10 \
    -H 'Content-Type: application/json' -d "$body" "$NEF/3gpp-monitoring-event/v1/$AFID/subscriptions" || true)"
  code="$(echo "$resp" | tail -1 | cut -d' ' -f1)"
  ttot="$(echo "$resp" | tail -1 | cut -d' ' -f2)"
  json="$(echo "$resp" | sed '$d')"
  loc="$(awk 'tolower($1)=="location:" {print $2}' /tmp/herald_hdr | tr -d '\r')"
  jq -cn --arg ch "$ch" --arg t "$t0" --arg code "$code" --arg tt "$ttot" --arg loc "$loc" --arg b "$json" \
    '{channel: $ch, t_ns: $t, http_code: ($code|tonumber), time_s: ($tt|tonumber), location: $loc, body: $b}' >> "$SUBS"
  case "$code" in
    201|200) log "abonnement $ch : HTTP $code en ${ttot} s (AF -> NEF -> UDM -> AMF)" ;;
    *) die "abonnement $ch refusé (HTTP $code) : $json
   Causes fréquentes : abonné sans GPSI msisdn-$H_FREE5GC_UE_MSISDN (02), UE non enregistré (03), OAuth2 actif." ;;
  esac
done

# --- 2. identifiants de corrélation (notification témoin) -------------------------------------
declare -A CORR=()
need="$(echo "$channels" | wc -w)"
last_path() { tail -n 1 "$H_PATH_AF_LOG" 2>/dev/null | jq -r '.path // empty'; }
for id in $(seq 1 400); do
  body="$(jq -cn --arg id "$id" --arg ts "$SENTINEL" --arg supi "$SUPI" \
    '{notifyCorrelationId: $id, reportList: [{type: "LOSS_OF_CONNECTIVITY", state: {active: true}, timeStamp: $ts, supi: $supi}]}')"
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 -H 'Content-Type: application/json' \
    -d "$body" "$NEF/nnef-callback/v1/notification/amf-event" || true)"
  if [ "$code" = "204" ]; then
    sleep 0.1
    p="$(last_path || true)"
    ch="${p#/notify/}"
    [ -n "$ch" ] && CORR[$ch]="$id" && log "canal $ch : corrélation $id"
    [ "${#CORR[@]}" -ge "$need" ] && break
  fi
done
[ "${#CORR[@]}" -ge "$need" ] || die "identifiants de corrélation incomplets (${!CORR[*]}) : le NEF a-t-il redémarré ?"

{
  echo "# écrit par bench/05_subscribe.sh le $(date -Iseconds)"
  echo "NEF_URL=$NEF"
  echo "NEF_CALLBACK=$NEF/nnef-callback/v1/notification/amf-event"
  echo "UE_SUPI=$SUPI"
  echo "UE_IP=$(ue_ip)"
  for ch in "${!CORR[@]}"; do
    v="$(echo "$ch" | tr '[:lower:]' '[:upper:]' | tr '.-' '__')"
    echo "CORR_${v}=${CORR[$ch]}"
  done
} > "$H_PATH_CHANNELS"
log "canaux écrits dans $H_PATH_CHANNELS"

# --- 3. abonnement au NWDAF (Nnwdaf_EventsSubscription, QOS_SUSTAINABILITY) ------------------------
NW="$(nwdaf_url)"
if curl -sf --max-time 3 "$NW/health" >/dev/null; then
  body="$(jq -n --arg supi "$SUPI" --arg uri "$AF/notify/nwdaf-direct" \
    '{eventSubscriptions: [{event: "QOS_SUSTAINABILITY", tgtUe: {supis: [$supi]}, qosRequ: {"5qi": 82}}],
      notificationURI: $uri, notifCorrId: "herald"}')"
  code="$(curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d "$body" \
    "$NW/nnwdaf-eventssubscription/v1/subscriptions" || true)"
  log "abonnement NWDAF (QOS_SUSTAINABILITY) : HTTP $code"
else
  log "NWDAF absent sur $NW : source prédictive non mesurée sur le banc (lancez bench/07_nwdaf.py)"
fi
log "terminé. Étape suivante : bench/06_qos_monitor.sh (terminal dédié) puis bench/10_campaign.sh"
