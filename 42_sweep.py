#!/usr/bin/env python3
"""Étape 42 : toutes les simulations de l'évaluation, puis un tableau unique.

- B0, B1 : une simulation par graine.
- B2 : chaque latence de référence (règle de vitesse fondée sur la latence).
- B3, B3u, B4 : chaque budget de risque ρ (frontière sécurité / efficacité).
- B3, B4 : chaque intervalle entre navettes (apport du préavis de flotte).
- B4 : rupture de contrat (chaîne ralentie), moniteur activé puis désactivé.
"""
import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from herald.config import ROOT, ensure_parent, load_config, paths


def jobs_for(cfg, quick: bool):
    sw = cfg["sweep"]
    seeds = sw["seeds"][:1] if quick else sw["seeds"]
    rhos = sw["rhos"]
    hws = sw["headways_s"]
    rho0 = cfg["herald"]["default_rho"]
    h0 = cfg["sim"]["headway_s"]
    jobs = []
    for s in seeds:
        for pol in ("B0_full", "B1_prudent"):
            jobs.append({"policy": pol, "seed": s})
        for lat in sw["latency_refs_s"]:
            jobs.append({"policy": "B2_latency", "seed": s, "latency_ref": lat})
        for rho in rhos:
            for pol in ("B3_herald", "B3u_uniform", "B4_herald_fleet"):
                jobs.append({"policy": pol, "seed": s, "rho": rho})
        for h in hws:
            for pol in ("B3_herald", "B4_herald_fleet"):
                jobs.append({"policy": pol, "seed": s, "rho": rho0, "headway": h})
        br = sw["breach"]
        for mon in ("on", "off"):
            jobs.append({"policy": "B4_herald_fleet", "seed": s, "rho": rho0, "headway": h0,
                         "breach_at": br["at_s"], "breach_delta": br["delta_s"], "monitor": mon})
    # mêmes paramètres = même simulation : on ne la lance qu'une fois
    uniq, seen = [], set()
    for j in jobs:
        jj = dict(j)
        jj.setdefault("rho", rho0)
        jj.setdefault("headway", h0)
        key = tuple(sorted(jj.items()))
        if key not in seen:
            seen.add(key)
            uniq.append(jj)
    return uniq


def run(job, config):
    cmd = [sys.executable, str(ROOT / "41_run_closed_loop.py"), "--policy", job["policy"], "--seed", str(job["seed"])]
    if config:
        cmd += ["--config", config]
    for k, flag in (("rho", "--rho"), ("headway", "--headway"), ("latency_ref", "--latency-ref"),
                    ("breach_at", "--breach-at"), ("breach_delta", "--breach-delta"), ("monitor", "--monitor")):
        if k in job:
            cmd += [flag, str(job[k])]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    return job, r.returncode, tail[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--quick", action="store_true", help="une seule graine")
    ap.add_argument("--jobs", type=int)
    ap.add_argument("--clean", action="store_true", help="efface les résultats JSON précédents")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    if a.clean and Path(P["cl_dir"]).exists():
        for f in Path(P["cl_dir"]).glob("*.json"):
            f.unlink()
    jobs = jobs_for(cfg, a.quick)
    n_par = int(a.jobs or cfg["sweep"]["jobs"])
    print(f"{len(jobs)} simulations, {n_par} en parallèle")
    fails = 0
    with ThreadPoolExecutor(max_workers=n_par) as ex:
        for i, (job, code, tail) in enumerate(ex.map(lambda j: run(j, a.config), jobs), 1):
            status = "ok" if code == 0 else f"ÉCHEC ({code})"
            fails += code != 0
            print(f"[{i}/{len(jobs)}] {status} {job} {'' if code == 0 else tail}")
    rows = []
    for f in sorted(Path(P["cl_dir"]).glob("*.json")):
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        d["file"] = f.name
        rows.append(d)
    df = pd.DataFrame(rows)
    out = ensure_parent(P["cl_summary"])
    df.to_csv(out, index=False)
    print(f"tableau : {out} ({len(df)} simulations, {fails} échecs)")
    if fails:
        print("Relancez une simulation en échec à la main (commande 41 affichée ci-dessus) pour voir l'erreur.")


if __name__ == "__main__":
    main()
