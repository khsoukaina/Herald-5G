#!/usr/bin/env bash
# Charge simple du NEF pendant la campagne : R requêtes/s sur son API nord (lecture des abonnements de l'AF).
#   bench/nef_load.sh 50
# Pour une charge plus réaliste, remplacez la commande dans config bench.loads par l'outil de stress de l'équipe.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
R="${1:-50}"
URL="$(nef_url)/3gpp-monitoring-event/v1/${H_AF_AF_ID}/subscriptions"
DT="$(awk -v r="$R" 'BEGIN { printf "%.4f", 1 / r }')"
log "charge NEF : $R req/s sur $URL"
trap 'kill 0' EXIT
while true; do
  curl -s -o /dev/null --max-time 2 "$URL" &
  sleep "$DT"
done
