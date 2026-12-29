#!/usr/bin/env bash
# Banc 08 : capture du trafic entre NF (SBI h2c), AF <-> NEF et NWDAF sur le pont Docker de free5GC.
#   bench/08_capture.sh start | stop
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

PIDF="$H_PATH_BENCH_DIR/tcpdump.pid"
case "${1:-}" in
  start)
    [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null && die "capture déjà en cours"
    ports=""
    for p in $H_SBI_HTTP2_PORTS $H_SBI_HTTP1_PORTS; do
      case " $ports " in *" $p "*) ;; *) ports="$ports $p" ;; esac
    done
    filter="$(for p in $ports; do printf 'tcp port %s or ' "$p"; done | sed 's/ or $//')"
    sudo tcpdump -i "$H_SBI_INTERFACE" -s 0 -U -w "$H_PATH_PCAP" "$filter" >/dev/null 2>&1 &
    echo $! > "$PIDF"
    sleep 1
    log "capture sur $H_SBI_INTERFACE ($filter) -> $H_PATH_PCAP"
    ;;
  stop)
    if [ -f "$PIDF" ]; then
      sudo pkill -INT -P "$(cat "$PIDF")" tcpdump 2>/dev/null || sudo kill -INT "$(cat "$PIDF")" 2>/dev/null || true
      rm -f "$PIDF"
      sleep 1
      sudo chown "$(id -u):$(id -g)" "$H_PATH_PCAP" 2>/dev/null || true
      log "capture arrêtée : $(du -h "$H_PATH_PCAP" | cut -f1)"
    else
      log "aucune capture en cours"
    fi
    ;;
  *) die "usage : $0 start|stop" ;;
esac
