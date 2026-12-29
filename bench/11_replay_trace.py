#!/usr/bin/env python3
"""Banc 11 : rejoue de vrais passages de navette sur le banc, en temps réel.

Pour chaque seconde d'un passage de test (data/traces/samples.parquet, préparé par 21) :
- le RTT de la trace devient un retard netem sur le GTP-U, moitié par sens (moins le RTT de base du banc) ;
- le débit montant de la trace devient une limite de débit netem sur le sens montant ;
- les KPI radio de la même seconde sont envoyés au NWDAF (rôle de la collecte de données OAM/RAN).
Le moniteur QoS (06) et le NWDAF (07) réagissent comme en exploitation ; leurs alertes passent par le vrai NEF.
On obtient ainsi, sur le banc, le préavis réellement livré par chaque source, dégradation par dégradation.

    python bench/11_replay_trace.py              # config replay.runs passages de test
    python bench/11_replay_trace.py --runs 1     # un seul passage
    python bench/11_replay_trace.py --run-ids 12 15
Nécessite sudo sans mot de passe pendant le rejeu (run_bench.sh garde sudo actif) : tc est appelé via nsenter.
"""
import argparse
import csv
import json
import math
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from herald.config import ensure_parent, load_config, paths  # noqa: E402


def container_pid(name: str) -> str:
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Pid}}", name], capture_output=True, text=True)
    pid = r.stdout.strip()
    if r.returncode != 0 or pid in ("", "0"):
        sys.exit(f"conteneur {name} introuvable ou arrêté")
    return pid


class Netem:
    def __init__(self, cfg):
        d = cfg["degradation"]
        self.iface = d["iface"]
        self.pid = {"ul": container_pid(d["ul_container"]), "dl": container_pid(d["dl_container"])}

    def set(self, side: str, opts: str):
        cmd = ["sudo", "-n", "nsenter", "-t", self.pid[side], "-n", "tc", "qdisc", "change", "dev", self.iface,
               "parent", "1:3", "handle", "30:", "netem"] + opts.split() + ["limit", "100000"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"tc a échoué ({' '.join(cmd)}) : {r.stderr.strip()}\n"
                     "  -> netem installé ? (bench/09_netem.sh init) ; sudo actif ? (sudo -v)")

    def clear(self):
        self.set("ul", "delay 0ms")
        self.set("dl", "delay 0ms")


def post(url, body, timeout=1.0):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def clean(v):
    if v is None:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if math.isnan(float(v)) else float(v)
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--runs", type=int, help="nombre de passages de test à rejouer")
    ap.add_argument("--run-ids", type=int, nargs="*", help="identifiants de passages précis")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    if not P["samples"].exists():
        sys.exit("pas de traces préparées : lancez d'abord 21_prepare_traces.py (et 22 pour le NWDAF)")
    df = pd.read_parquet(P["samples"])
    if a.run_ids:
        runs = list(a.run_ids)
    else:
        test = df.loc[df["split"] == "test", "run_id"].unique().tolist() or df["run_id"].unique().tolist()
        n_runs = a.runs or int(cfg["replay"]["runs"])
        if P["events"].exists():
            ev = pd.read_parquet(P["events"])
            cnt = ev[ev["run_id"].isin(test)].groupby("run_id").size()
            ranked = sorted(test, key=lambda r: -int(cnt.get(r, 0)))
            runs = [r for r in ranked if cnt.get(r, 0) > 0][:n_runs] or ranked[:n_runs]
            print("passages de test choisis (les plus dégradés) : "
                  + ", ".join(f"{r} ({int(cnt.get(r, 0))} dégradations)" for r in runs), flush=True)
        else:
            runs = test[:n_runs]
    base = float(P["base_rtt"].read_text().strip()) if P["base_rtt"].exists() else float(cfg["degradation"]["base_rtt_ms"])
    nw_url = f"http://127.0.0.1:{int(cfg['nwdaf']['listen_port'])}/herald/data-collection"
    feats = [c for c in df.columns if c.startswith("f_")]
    net = Netem(cfg)
    out = ensure_parent(P["replay_runs"])
    new = not out.exists()
    steps_log = open(ensure_parent(P["bench_dir"] / "replay_steps.jsonl"), "a", encoding="utf-8")
    print(f"rejeu de {len(runs)} passage(s) : {runs} ; RTT de base du banc {base:.1f} ms", flush=True)
    try:
        with open(out, "a", newline="", encoding="utf-8") as fo:
            w = csv.writer(fo)
            if new:
                w.writerow(["run_id", "t_start_ns", "t_end_ns", "t_trace0", "n_steps"])
            for rid in runs:
                g = df[df["run_id"] == rid].sort_values("t")
                if g.empty:
                    print(f"passage {rid} absent, ignoré")
                    continue
                t0_trace = float(g["t"].iloc[0])
                net.clear()
                time.sleep(2)
                t0 = time.monotonic()
                t_start = time.time_ns()
                n = 0
                codes = {}
                for _, r in g.iterrows():
                    target = t0 + (float(r["t"]) - t0_trace)
                    dt = target - time.monotonic()
                    if dt > 0:
                        time.sleep(dt)
                    rtt = r.get("rtt_ms")
                    d = 0.0 if rtt is None or not np.isfinite(rtt) else max(0.0, (float(rtt) - base) / 2.0)
                    ul = r.get("ul_mbps")
                    ul_opt = f" rate {max(float(ul), 0.05):.3f}mbit" if ul is not None and np.isfinite(ul) else ""
                    t_apply = time.time_ns()
                    net.set("ul", f"delay {d:.1f}ms{ul_opt}")
                    net.set("dl", f"delay {d:.1f}ms")
                    row = {"run_id": clean(rid), "t": clean(r["t"]), "s": clean(r.get("s")),
                           "rtt_ms": clean(rtt), "ul_mbps": clean(ul)}
                    row.update({c: clean(r[c]) for c in feats})
                    code = post(nw_url, row)
                    codes[code] = codes.get(code, 0) + 1
                    steps_log.write(json.dumps({"run_id": clean(rid), "t_trace": clean(r["t"]), "t_apply_ns": t_apply,
                                                "delay_ms_per_dir": d, "ul_mbps": clean(ul), "nwdaf_http": code}) + "\n")
                    n += 1
                t_end = time.time_ns()
                net.clear()
                w.writerow([rid, t_start, t_end, t0_trace, n])
                fo.flush()
                print(f"passage {rid} rejoué ({n} s) ; réponses du NWDAF : {codes}", flush=True)
                if not any(c in (200, 202) for c in codes):
                    print("ATTENTION : le NWDAF n'a accepté aucune donnée (0 = injoignable) : voir data/bench/nwdaf.out",
                          flush=True)
                time.sleep(float(cfg["replay"]["recovery_s"]))
    except KeyboardInterrupt:
        print("interrompu")
    finally:
        net.clear()
        steps_log.close()


if __name__ == "__main__":
    main()
