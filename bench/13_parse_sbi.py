#!/usr/bin/env python3
"""Banc 13 : délais de chaque maillon à partir de la capture (tshark).

- HTTP/2 (SBI entre NF de free5GC, h2c) : appariement requête / réponse par (flux TCP, flux HTTP/2).
- HTTP/1.1 (AF -> NEF, moniteur -> NEF, NEF -> AF, NWDAF) : champ http.time de tshark.
Le délai d'un maillon est approché par le temps de réponse de la requête émetteur -> destinataire.
Le port 8000 porte les deux (SBI en h2c, API nord en HTTP/1.1) : chaque passe tshark décode l'un des deux
et ignore l'autre. Noms des NF : data/bench/nf_ips.json (écrit par 03_ue_up.sh), clés « ip » ou « ip:port ».
"""
import argparse
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from herald.config import ensure_parent, load_config, paths  # noqa: E402


def tshark(pcap, display_filter, fields, decode_as):
    cmd = ["tshark", "-r", str(pcap), "-Y", display_filter, "-T", "fields", "-E", "separator=\t",
           "-E", "occurrence=f", "-E", "header=y"]
    for d in decode_as:
        cmd += ["-d", d]
    for f in fields:
        cmd += ["-e", f]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"tshark a échoué : {r.stderr.strip()}")
    if not r.stdout.strip():
        return pd.DataFrame(columns=fields)
    return pd.read_csv(io.StringIO(r.stdout), sep="\t", dtype=str)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--pcap", help="remplace le chemin par défaut")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    pcap = a.pcap or P["pcap"]
    if shutil.which("tshark") is None:
        sys.exit("tshark introuvable : sudo apt install tshark")
    names = {str(k): v for k, v in (cfg["sbi"].get("nf_ips") or {}).items()}
    if P["nf_ips"].exists():
        names.update(json.loads(P["nf_ips"].read_text()))

    def name(ip, port=None):
        return names.get(f"{ip}:{port}") or names.get(str(ip)) or str(ip)

    # --- HTTP/2 -------------------------------------------------------------
    dec2 = [f"tcp.port=={p},http2" for p in cfg["sbi"]["http2_ports"]]
    h2 = tshark(pcap, "http2.type == 1",
                ["frame.time_epoch", "ip.src", "ip.dst", "tcp.srcport", "tcp.dstport", "tcp.stream", "http2.streamid",
                 "http2.headers.method", "http2.headers.path", "http2.headers.status"], dec2)
    rows = []
    if not h2.empty:
        h2["t"] = pd.to_numeric(h2["frame.time_epoch"], errors="coerce")
        req = h2[h2["http2.headers.method"].notna()].copy()
        rsp = h2[h2["http2.headers.status"].notna()].copy()
        key = ["tcp.stream", "http2.streamid"]
        req = req.drop_duplicates(key, keep="first")
        rsp = rsp.drop_duplicates(key, keep="first")
        m = req.merge(rsp[key + ["t", "http2.headers.status"]], on=key, suffixes=("_req", "_rsp"))
        m = m[m["t_rsp"] >= m["t_req"]]
        for _, r in m.iterrows():
            rows.append({"proto": "http2", "t_req": r["t_req"], "src_ip": r["ip.src"], "dst_ip": r["ip.dst"],
                         "src_name": name(r["ip.src"]), "dst_name": name(r["ip.dst"], r["tcp.dstport"]),
                         "method": r["http2.headers.method"], "path": r["http2.headers.path"],
                         "status": r["http2.headers.status_rsp"], "latency_ms": (r["t_rsp"] - r["t_req"]) * 1000})

    # --- HTTP/1.1 ------------------------------------------------------------
    dec1 = [f"tcp.port=={p},http" for p in cfg["sbi"]["http1_ports"]]
    h1 = tshark(pcap, "http.response and http.time",
                ["frame.time_epoch", "ip.src", "ip.dst", "tcp.srcport", "http.time", "http.response_for.uri",
                 "http.response.code"],
                dec1)
    if not h1.empty:
        for _, r in h1.iterrows():
            lat = pd.to_numeric(r["http.time"], errors="coerce")
            t = pd.to_numeric(r["frame.time_epoch"], errors="coerce")
            if pd.isna(lat) or pd.isna(t):
                continue
            rows.append({"proto": "http1", "t_req": t - lat, "src_ip": r["ip.dst"], "dst_ip": r["ip.src"],
                         "src_name": name(r["ip.dst"]), "dst_name": name(r["ip.src"], r["tcp.srcport"]),
                         "method": "", "path": r["http.response_for.uri"], "status": r["http.response.code"],
                         "latency_ms": lat * 1000})

    df = pd.DataFrame(rows, columns=["proto", "t_req", "src_ip", "dst_ip", "src_name", "dst_name", "method", "path",
                                     "status", "latency_ms"])
    out = ensure_parent(P["sbi_pairs"])
    df.to_csv(out, index=False)
    summ = (df.groupby(["src_name", "dst_name", "proto"])["latency_ms"]
            .agg(n="size", median="median", p95=lambda x: x.quantile(0.95), max="max").reset_index())
    summ.to_csv(P["sbi_hops"], index=False)
    print(f"{len(df)} échanges appariés -> {out}")
    print(summ.to_string(index=False) if not summ.empty else "aucun échange : vérifiez ports, interface et h2c")
    missing = [f"{s}->{d}" for chain in cfg["sbi"]["chains"].values() for s, d in chain
               if summ.empty or summ[(summ.src_name == s) & (summ.dst_name == d)].empty]
    if missing:
        print("\nMaillons absents de la capture : " + ", ".join(sorted(set(missing))))
        print("   QOSMON->AF et NWDAF->AF viennent des journaux (14_bench_summary.py) ; les autres maillons absents")
        print("   de free5GC (ex. PCF->NEF) prennent les délais SBI groupés du même cœur, marqués comme tels.")


if __name__ == "__main__":
    main()
