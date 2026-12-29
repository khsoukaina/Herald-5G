#!/usr/bin/env bash
# Banc 02 : enregistre l'abonné de l'UE dans free5GC via l'API de la WebUI (comme le formulaire web).
# Part de l'abonné modèle que la WebUI fournit (/api/sample) et y met la SUPI, les clés et le MSISDN
# de config/herald.yaml (identiques à config/uecfg.yaml de free5gc-compose). Le MSISDN sert de GPSI :
# c'est par lui que le NEF retrouve l'UE (msisdn-0900000000).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

WEB="$H_FREE5GC_WEBUI_URL"
SUPI="$H_FREE5GC_UE_SUPI"
PLMN="$H_FREE5GC_UE_PLMN"

for _ in $(seq 30); do curl -s -o /dev/null "$WEB" && break; sleep 2; done
TOKEN="$(curl -s -X POST -H 'Content-Type: application/json' \
  -d "{\"username\":\"$H_FREE5GC_WEBUI_USER\",\"password\":\"$H_FREE5GC_WEBUI_PASSWORD\"}" \
  "$WEB/api/login" | jq -r '.access_token // empty')"
[ -n "$TOKEN" ] || die "connexion à la WebUI refusée ($WEB, utilisateur $H_FREE5GC_WEBUI_USER)"

sample="$(curl -s -H "Token: $TOKEN" "$WEB/api/sample")"
echo "$sample" | jq -e '.AuthenticationSubscription' >/dev/null || die "abonné modèle illisible : $sample"

body="$(echo "$sample" | jq \
  --arg supi "$SUPI" --arg plmn "$PLMN" --arg k "$H_FREE5GC_UE_KEY" --arg opc "$H_FREE5GC_UE_OPC" \
  --arg gpsi "msisdn-$H_FREE5GC_UE_MSISDN" '
  .ueId = $supi | .plmnID = $plmn
  | .AuthenticationSubscription.permanentKey.permanentKeyValue = $k
  | .AuthenticationSubscription.opc.opcValue = $opc
  | .AuthenticationSubscription.milenage.op.opValue = ""
  | .AccessAndMobilitySubscriptionData.gpsis = [$gpsi]')"

code="$(curl -s -o /dev/null -w '%{http_code}' -H "Token: $TOKEN" "$WEB/api/subscriber/$SUPI/$PLMN")"
if [ "$code" = "200" ] && curl -s -H "Token: $TOKEN" "$WEB/api/subscriber/$SUPI/$PLMN" | jq -e '.ueId? // .AuthenticationSubscription?' >/dev/null 2>&1; then
  log "abonné $SUPI déjà présent : remplacement"
  curl -s -o /dev/null -X DELETE -H "Token: $TOKEN" "$WEB/api/subscriber/$SUPI/$PLMN"
fi
code="$(curl -s -o /tmp/herald_sub.out -w '%{http_code}' -X POST -H "Token: $TOKEN" -H 'Content-Type: application/json' \
  -d "$body" "$WEB/api/subscriber/$SUPI/$PLMN")"
case "$code" in
  200|201|204) log "abonné $SUPI créé (GPSI msisdn-$H_FREE5GC_UE_MSISDN)" ;;
  *) die "création refusée (HTTP $code) : $(cat /tmp/herald_sub.out)" ;;
esac
log "terminé. Étape suivante : bench/03_ue_up.sh"
