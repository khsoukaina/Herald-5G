#!/usr/bin/env python3
"""Banc 07 : NWDAF minimal pour free5GC (free5GC n'a pas de NWDAF ; les NWDAF open source pour free5GC
font de l'analytique de mobilité ou d'enregistrement, pas de durabilité QoS).

Ce qu'il fait, en suivant la forme 3GPP :
- s'enregistre dans le vrai NRF de free5GC comme NF de type NWDAF (Nnrf_NFManagement), au mieux ;
- sert Nnwdaf_EventsSubscription (TS 29.520) pour l'événement QOS_SUSTAINABILITY :
    POST   /nnwdaf-eventssubscription/v1/subscriptions
    DELETE /nnwdaf-eventssubscription/v1/subscriptions/{id}
- reçoit ses données d'entrée sur /herald/data-collection (rôle de la collecte OAM/RAN : ici, les KPI radio
  des traces, envoyés au rythme réel par 11_replay_trace.py) ;
- calcule le score du modèle entraîné par 22_train_predictor.py (probabilité d'une dégradation dans les
  H prochaines secondes) et lève une alerte quand il dépasse θ (avec période réfractaire) ;
- livre l'alerte : deliver=nef -> par le VRAI NEF (porteur Monitoring Event, canal « nwdaf ») ;
                   deliver=direct -> notification Nnwdaf vers l'AF abonné (AF de confiance, sans NEF).

Écarts au standard (à écrire dans le papier, voir 81_tab_3gpp.py) :
- analyse QoS sustainability pour UN UE (la navette), alors que TS 23.288 §6.9 la définit pour une zone ou un
  trajet d'intérêt et « any UE » ;
- collecte de données : KPI radio des traces poussés sur /herald/data-collection (au lieu d'OAM / NG-RAN / DCCF) ;
- exposition à l'AF : le NEF de free5GC n'implémente pas AnalyticsExposure (TS 29.522) ; l'alerte emprunte donc
  le canal Monitoring Event du vrai NEF (TS 29.122) comme porteur. Le saut par le NEF est réel et mesuré.
    python bench/07_nwdaf.py          (laisser tourner dans un terminal)
"""
import argparse
import json
import pickle
import sys
import threading
import time
import urllib.request
import uuid
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from herald.config import ensure_parent, load_config, paths  # noqa: E402
from herald.predictor import make_features, operating_theta  # noqa: E402

SUB_PATH = "/nnwdaf-eventssubscription/v1/subscriptions"


def rfc3339_ns(t_ns: int) -> str:
    s, ns = divmod(int(t_ns), 1_000_000_000)
    return datetime.fromtimestamp(s, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{ns:09d}Z"


def post_json(url: str, body: dict, timeout: float = 5.0) -> int:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def read_env_file(path: Path) -> dict:
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


class Nwdaf:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.P = paths(cfg)
        nc = cfg["nwdaf"]
        self.theta = operating_theta(nc["theta"], self.P)
        self.deliver = str(nc["deliver"])
        self.history = float(nc["history_s"])
        self.collect_delay = float(nc.get("collection_delay_ms", 0)) / 1000.0   # retard de collecte OAM simulé
        self.refractory = float(cfg["predictor"]["refractory_s"])
        self.lock = threading.Lock()
        self.errors_seen: set = set()
        self.subs: dict[str, dict] = {}
        self.buf: deque = deque()
        self.prev_on = False
        self.last_alarm_t = -np.inf
        self.run_id = None
        self.model = None
        if self.P["pred_model"].exists():
            with open(self.P["pred_model"], "rb") as f:
                self.model = pickle.load(f)
            print(f"modèle chargé : {self.model['kind']}, horizon {self.model['horizon_s']} s, "
                  f"{len(self.model['columns'])} variables", flush=True)
        else:
            print(f"ATTENTION : pas de modèle ({self.P['pred_model']}) : lancez 22_train_predictor.py", flush=True)
        self.log_path = ensure_parent(self.P["nwdaf_log"])
        self.horizon = float(self.model["horizon_s"]) if self.model else float(cfg["predictor"]["horizon_s"])
        self.ul_thr = cfg.get("requirement", {}).get("ul_mbps")

    # -- données d'entrée ------------------------------------------------------------
    def ingest(self, row: dict) -> dict:
        t_in = time.time_ns()
        if self.model is None:
            return {"score": None}
        with self.lock:
            if row.get("run_id") != self.run_id:          # nouveau passage : on repart de zéro
                self.buf.clear()
                self.prev_on, self.last_alarm_t, self.run_id = False, -np.inf, row.get("run_id")
            self.buf.append(row)
            while self.buf and float(row["t"]) - float(self.buf[0]["t"]) > self.history:
                self.buf.popleft()
            df = pd.DataFrame(list(self.buf))
            df["run_id"] = df["run_id"].fillna(0)
            for c in ("rtt_ms", "ul_mbps", "s", "t"):
                if c not in df:
                    df[c] = np.nan
            X = make_features(df).reindex(columns=self.model["columns"])
            score = float(self.model["model"].predict_proba(X.iloc[[-1]])[:, 1][0])
            t = float(row["t"])
            on = score >= self.theta
            fire = on and not self.prev_on and t - self.last_alarm_t >= self.refractory
            self.prev_on = on
            if fire:
                self.last_alarm_t = t
        if fire:
            t_alarm = time.time_ns()
            rec = {"t_alarm_ns": t_alarm, "t_in_ns": t_in, "t_trace": t, "run_id": row.get("run_id"),
                   "score": score, "theta": self.theta, "deliver": self.deliver, "horizon_s": self.horizon,
                   "carrier": "nef-monitoring-event (stand-in for TS 29.522 AnalyticsExposure)"
                   if self.deliver == "nef" else "nnwdaf-eventssubscription (TS 29.520)"}
            threading.Thread(target=self.notify, args=(rec,), daemon=True).start()
        return {"score": score, "alarm": bool(fire)}

    # -- livraison de l'alerte ----------------------------------------------------------
    def notify(self, rec: dict):
        ts = rfc3339_ns(rec["t_alarm_ns"])
        if self.deliver == "nef":
            ch = read_env_file(self.P["channels"])
            corr, url = ch.get("CORR_NWDAF"), ch.get("NEF_CALLBACK")
            if corr and url:
                body = {"notifyCorrelationId": corr,
                        "reportList": [{"type": "LOSS_OF_CONNECTIVITY", "state": {"active": True},
                                        "timeStamp": ts, "supi": ch.get("UE_SUPI", "")}]}
                rec["t_send_ns"] = time.time_ns()
                rec["http_code"] = post_json(url, body)
            else:
                rec["http_code"] = -1
                rec["error"] = "canal nwdaf inconnu (bench/05_subscribe.sh)"
        else:
            with self.lock:
                subs = list(self.subs.items())
            codes = []
            for sid, s in subs:
                # TS 29.520 QosSustainabilityInfo : fenêtre [startTs, endTs] où le seuil risque d'être franchi,
                # seuil de débit RAN (ranUeThrouThd) et confiance ; pas d'applicableArea (analyse pour un seul UE)
                info = {"startTs": ts, "endTs": rfc3339_ns(rec["t_alarm_ns"] + int(self.horizon * 1e9)),
                        "confidence": int(round(100 * rec["score"]))}
                if self.ul_thr is not None:
                    info["ranUeThrouThd"] = f"{float(self.ul_thr):g} Mbps"
                body = {"subscriptionId": sid, "notifCorrId": s.get("notifCorrId"),
                        "eventNotifications": [{"event": "QOS_SUSTAINABILITY", "timeStampGen": ts,
                                                "qosSustainInfos": [info]}]}
                rec["t_send_ns"] = time.time_ns()
                codes.append(post_json(s["notificationURI"], body))
            rec["http_code"] = codes
        with self.lock, open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"alerte NWDAF t_trace={rec['t_trace']:.0f} score={rec['score']:.2f} -> {rec['http_code']}", flush=True)


def register_nrf(cfg: dict, nrf_url: str, host_ip: str, port: int, inst: str):
    profile = {
        "nfInstanceId": inst, "nfType": "NWDAF", "nfStatus": "REGISTERED", "ipv4Addresses": [host_ip],
        "nfServices": [{"serviceInstanceId": "nnwdaf-evts-1", "serviceName": "nnwdaf-eventssubscription",
                        "versions": [{"apiVersionInUri": "v1", "apiFullVersion": "1.0.0"}], "scheme": "http",
                        "nfServiceStatus": "REGISTERED",
                        "ipEndPoints": [{"ipv4Address": host_ip, "transport": "TCP", "port": port}]}],
    }
    req = urllib.request.Request(f"{nrf_url}/nnrf-nfm/v1/nf-instances/{inst}", data=json.dumps(profile).encode(),
                                 method="PUT", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            print(f"enregistré dans le NRF ({nrf_url}) : HTTP {r.status}", flush=True)
    except (urllib.error.HTTPError, OSError) as e:
        print(f"ATTENTION : enregistrement NRF impossible ({e}) ; le NWDAF fonctionne quand même", flush=True)


def make_handler(nw: Nwdaf):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def _reply(self, code, payload=None, headers=None):
            data = b"" if payload is None else json.dumps(payload).encode()
            self.send_response(code)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if data:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n)) if n > 0 else {}

        def do_GET(self):
            if self.path.rstrip("/") == "/health":
                self._reply(200, {"status": "ok", "model": nw.model is not None, "deliver": nw.deliver})
            else:
                self._reply(404, {"cause": "RESOURCE_NOT_FOUND"})

        def do_POST(self):
            try:
                body = self._body()
            except ValueError:
                return self._reply(400, {"cause": "INVALID_JSON"})
            if self.path.rstrip("/") == SUB_PATH:
                evs = [e.get("event") for e in body.get("eventSubscriptions", [])]
                if "QOS_SUSTAINABILITY" not in evs or not body.get("notificationURI"):
                    return self._reply(400, {"cause": "UNSUPPORTED_EVENT_OR_MISSING_URI"})
                sid = str(uuid.uuid4())
                with nw.lock:
                    nw.subs[sid] = body
                host = self.headers.get("Host", "")
                return self._reply(201, body, {"Location": f"http://{host}{SUB_PATH}/{sid}"})
            if self.path.rstrip("/") == "/herald/data-collection":
                if nw.collect_delay > 0:            # la donnée n'est disponible qu'après le délai de collecte
                    threading.Timer(nw.collect_delay, nw.ingest, args=(body,)).start()
                    return self._reply(202, {"queued_s": nw.collect_delay})
                try:
                    return self._reply(200, nw.ingest(body))
                except (KeyError, ValueError) as e:
                    return self._reply(400, {"cause": str(e)})
                except Exception as e:  # noqa: BLE001 : toute erreur doit apparaître dans nwdaf.out
                    import traceback
                    key = type(e).__name__
                    if key not in nw.errors_seen:
                        nw.errors_seen.add(key)
                        print(f"ERREUR sur une donnée reçue : {key}: {e}", flush=True)
                        traceback.print_exc()
                    return self._reply(500, {"cause": f"{key}: {e}"})
            self._reply(404, {"cause": "RESOURCE_NOT_FOUND"})

        def do_DELETE(self):
            if self.path.startswith(SUB_PATH + "/"):
                sid = self.path.rsplit("/", 1)[-1]
                with nw.lock:
                    found = nw.subs.pop(sid, None)
                return self._reply(204 if found else 404)
            self._reply(404)

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--nrf", help="URL du NRF (défaut : IP du conteneur nrf)")
    a = ap.parse_args()
    cfg = load_config(a.config)
    nw = Nwdaf(cfg)
    port = int(cfg["nwdaf"]["listen_port"])
    host_ip = cfg["free5gc"]["host_ip"]
    nrf = a.nrf
    if not nrf:
        import subprocess
        r = subprocess.run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                            "nrf"], capture_output=True, text=True)
        nrf = f"http://{r.stdout.strip()}:8000" if r.returncode == 0 and r.stdout.strip() else None
    if nrf:
        register_nrf(cfg, nrf, host_ip, port, cfg["nwdaf"]["nf_instance_id"])
    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(nw))
    srv.daemon_threads = True
    print(f"NWDAF à l'écoute sur 0.0.0.0:{port} (livraison : {nw.deliver}, θ = {nw.theta})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
