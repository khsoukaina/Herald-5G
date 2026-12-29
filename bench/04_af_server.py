#!/usr/bin/env python3
"""Banc 04 : AF HERALD. Reçoit les notifications du NEF (et du NWDAF en mode direct) et note l'heure
d'arrivée de chacune à la nanoseconde, avant même de lire le corps.

Bibliothèque standard seulement. Le NEF de free5GC rappelle l'AF en HTTP/1.1 : ce serveur suffit.
    python bench/04_af_server.py             (laisser tourner dans un terminal)
    curl http://10.100.200.1:9000/health     (vérification)
Chaque notification devient une ligne JSON de data/bench/af_notifications.jsonl :
    {"t_recv_ns": ..., "path": "/notify/mon-0.8", "client": "10.100.200.12", "body": {...}}
"""
import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from herald.config import ensure_parent, load_config, paths  # noqa: E402

LOCK = threading.Lock()


def make_handler(log_path):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # pas de journal HTTP verbeux
            return

        def _reply(self, code, payload=None):
            data = b"" if payload is None else json.dumps(payload).encode()
            self.send_response(code)
            if data:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def do_GET(self):
            if self.path.rstrip("/") == "/health":
                self._reply(200, {"status": "ok"})
            else:
                self._reply(404, {"error": "not found"})

        def do_POST(self):
            t_recv = time.time_ns()
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n > 0 else b""
            try:
                body = json.loads(raw) if raw else None
            except ValueError:
                body = {"_raw": raw.decode("utf-8", "replace")}
            rec = {"t_recv_ns": t_recv, "path": self.path, "client": self.client_address[0], "body": body}
            with LOCK, open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            self._reply(204)

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    log_path = ensure_parent(P["af_log"])
    port = int(cfg["af"]["listen_port"])
    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(log_path))
    srv.daemon_threads = True
    print(f"AF HERALD à l'écoute sur 0.0.0.0:{port} -> {log_path}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
