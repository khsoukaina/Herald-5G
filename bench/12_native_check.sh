#!/usr/bin/env bash
# Banc 12 : l'alerte native arrive-t-elle ? L'UE disparaît vraiment (nr-ue arrêté) pendant ue_down_s secondes ;
# on compte les notifications LOSS_OF_CONNECTIVITY reçues par l'AF sur le canal « native »
# (chemin standard AMF -> NEF -> AF, abonnement créé par 05). Puis l'UE redémarre.
# Résultat attendu avec free5GC v4.3.1 : zéro (l'AMF stocke l'abonnement mais n'émet pas l'événement).
#   bench/12_native_check.sh            (config bench.native_check)
#   bench/12_native_check.sh --reps 1   un seul essai
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
REPS="$H_BENCH_NATIVE_CHECK_REPETITIONS"
[ "${1:-}" = "--reps" ] && REPS="${2:?nombre d essais}"

OUT="$H_PATH_NATIVE_CHECK"
[ -f "$OUT" ] || echo "rep,t_down_ns,t_up_ns,wait_s,n_native" > "$OUT"
count_native() {   # notifications natives reçues après $1 (ns), témoins de 05 (horodatés 2000-01-01) exclus
  [ -f "$H_PATH_AF_LOG" ] || { echo 0; return; }
  "$PY" - "$H_PATH_AF_LOG" "$1" <<'EOF'
import json, sys
n = 0
for line in open(sys.argv[1], encoding="utf-8"):
    try:
        r = json.loads(line)
    except ValueError:
        continue
    reps = ((r.get("body") or {}).get("monitoringEventReports") or [{}])
    if r.get("path") == "/notify/native" and int(r["t_recv_ns"]) > int(sys.argv[2]) \
            and not str(reps[0].get("eventTime", "")).startswith("2000-"):
        n += 1
print(n)
EOF
}

for rep in $(seq 1 "$REPS"); do
  t_down="$(now_ns)"
  log "essai $rep : arrêt de l'UE pendant ${H_BENCH_NATIVE_CHECK_UE_DOWN_S} s"
  docker exec ueransim pkill -f nr-ue || true
  sleep "$H_BENCH_NATIVE_CHECK_UE_DOWN_S"
  n="$(count_native "$t_down")"
  log "notifications natives reçues : $n"
  docker exec -d ueransim sh -c './nr-ue -c ./config/uecfg.yaml > /tmp/nr-ue.log 2>&1'
  for _ in $(seq 60); do [ -n "$(ue_ip)" ] && break; sleep 1; done
  t_up="$(now_ns)"
  echo "$rep,$t_down,$t_up,$H_BENCH_NATIVE_CHECK_UE_DOWN_S,$n" >> "$OUT"
  sleep 10
done
log "résultat : $OUT"
