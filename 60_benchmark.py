#!/usr/bin/env python3
"""Étape 60 : benchmark avec et sans HERALD, dans les mêmes conditions (même ligne, mêmes dégradations,
mêmes graines, même budget de risque, même intervalle entre navettes).

Configurations comparées (config benchmark.policies), du plus simple au plus complet :
  S0_aucune_alerte  aucune alerte réseau : free5GC tel quel (l'alerte native n'est jamais émise, mesuré par le banc)
  B0_full           NEF standard 3GPP : alerte réactive, la navette roule à pleine vitesse
  B2_latency        NEF standard + vitesse réglée sur la latence (état de l'art)
  S2_nef_garde      NEF + moniteur QoS (seuil de garde), sans IA
  B3_herald         HERALD : NEF + moniteur + NWDAF avec le modèle choisi par 22
  B4_herald_fleet   HERALD complet : + préavis de la navette de tête

Sorties : results/benchmark/*.json (une simulation chacune), results/tables/benchmark.csv,
results/figures/fig_benchmark.png, et, si le banc a rejoué les traces, results/tables/benchmark_bench.csv
(préavis réellement mesuré sur free5GC pour chaque source).
"""
import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from herald.config import ROOT, ensure_parent, load_config, paths  # noqa: E402


def run(policy, seed, config):
    out = f"../benchmark/{policy}_s{seed}.json"
    cmd = [sys.executable, str(ROOT / "41_run_closed_loop.py"), "--policy", policy, "--seed", str(seed), "--out", out]
    if config:
        cmd += ["--config", config]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    return policy, seed, r.returncode, tail[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--jobs", type=int)
    ap.add_argument("--seeds", type=int, nargs="*")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    bc = cfg["benchmark"]
    labels = dict(bc["policies"])
    seeds = a.seeds or bc["seeds"]
    out_dir = Path(P["results"]) / "benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*.json"):
        f.unlink()
    jobs = [(p, s) for p in labels for s in seeds]
    n_par = int(a.jobs or cfg["sweep"]["jobs"])
    print(f"benchmark : {len(labels)} configurations × {len(seeds)} graines = {len(jobs)} simulations")
    fails = 0
    with ThreadPoolExecutor(max_workers=n_par) as ex:
        for i, (pol, s, code, tail) in enumerate(ex.map(lambda j: run(*j, a.config), jobs), 1):
            fails += code != 0
            print(f"[{i}/{len(jobs)}] {'ok' if code == 0 else 'ÉCHEC'} {pol} graine {s} {'' if code == 0 else tail}")

    rows = []
    for f in sorted(out_dir.glob("*.json")):
        with open(f, encoding="utf-8") as fh:
            rows.append(json.load(fh))
    if not rows:
        sys.exit("aucune simulation réussie : relancez une commande 41 à la main pour voir l'erreur")
    df = pd.DataFrame(rows)
    agg = (df.groupby("policy")
           .agg(n=("seed", "size"),
                exposure_pct=("exposure", lambda x: 100 * x.mean()), exposure_sd=("exposure", lambda x: 100 * x.std()),
                unsafe_per_100km=("unsafe_per_100km", "mean"),
                mean_lap_s=("mean_lap_s", "mean"), lap_sd=("mean_lap_s", "std"),
                false_slowdowns_per_km=("false_slowdowns_per_km", "mean"),
                mrm_time_s=("mrm_time_s", "mean"), v_cap_mean=("planned_v_cap_mean", "mean"))
           .reindex([p for p in labels if p in set(df["policy"])]).reset_index())
    agg.insert(1, "configuration", agg["policy"].map(labels))
    ref = agg.loc[agg["policy"] == "B0_full"]
    if not ref.empty:
        e0, l0 = float(ref["exposure_pct"].iloc[0]), float(ref["mean_lap_s"].iloc[0])
        agg["exposure_vs_nef_standard"] = agg["exposure_pct"] - e0
        agg["lap_vs_nef_standard_pct"] = 100 * (agg["mean_lap_s"] - l0) / l0
    tab = ensure_parent(P["tables_dir"] / "benchmark.csv")
    agg.to_csv(tab, index=False)
    with pd.option_context("display.max_columns", 20, "display.width", 200):
        print("\nBenchmark (moyenne sur les graines) :")
        print(agg[["policy", "exposure_pct", "unsafe_per_100km", "mean_lap_s", "false_slowdowns_per_km",
                   "mrm_time_s"]].to_string(index=False, float_format=lambda v: f"{v:.2f}"))

    # --- figure : sûreté et efficacité côte à côte ------------------------------------------
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9, 3.6))
    y = np.arange(len(agg))
    colors = ["#9e9e9e" if p.startswith(("S0", "B0", "B2")) else "#f2a541" if p.startswith("S2") else "#1f9e89"
              for p in agg["policy"]]
    ax1.barh(y, agg["exposure_pct"], xerr=agg["exposure_sd"].fillna(0), color=colors)
    ax1.set_yticks(y, agg["configuration"], fontsize=7)
    ax1.invert_yaxis()
    ax1.set_xlabel("dégradations abordées trop vite (%)")
    ax2.barh(y, agg["mean_lap_s"], xerr=agg["lap_sd"].fillna(0), color=colors)
    ax2.set_yticks(y, [""] * len(y))
    ax2.invert_yaxis()
    ax2.set_xlabel("temps de tour moyen (s)")
    for ax in (ax1, ax2):
        ax.grid(axis="x", alpha=0.3)
    fig.suptitle("Avec et sans HERALD, mêmes dégradations et mêmes graines", fontsize=9)
    fig.tight_layout()
    fd = Path(P["fig_dir"])
    fd.mkdir(parents=True, exist_ok=True)
    fig.savefig(fd / "fig_benchmark.png", dpi=150)
    plt.close(fig)

    # --- ce que le banc free5GC a mesuré pour chaque source, s'il a rejoué les traces -----------
    if P["bench_replay"].exists():
        rp = pd.read_csv(P["bench_replay"])
        names = {"reactive_bench": "NEF + moniteur, seuil normal", "guard": "NEF + moniteur, seuil de garde",
                 "predictive_bench": "NEF + NWDAF (modèle IA)"}
        rb = (rp.groupby(["source", "param"])["notice_s"]
              .agg(n="size", warned=lambda x: x.notna().mean(), notice_median_s="median",
                   positive=lambda x: (x > 0).mean()).reset_index())
        rb.insert(0, "configuration", rb["source"].map(names).fillna(rb["source"]))
        nat = Path(P["tables_dir"]) / "native_check.csv"
        if nat.exists():
            nc = pd.read_csv(nat)
            rb = pd.concat([pd.DataFrame([{"configuration": "free5GC tel quel (alerte native)", "source": "native",
                                           "n": int(nc["essais"].sum()),
                                           "warned": int(nc["avec_notification_native"].sum()) / max(int(nc["essais"].sum()), 1)}]),
                            rb], ignore_index=True)
        rb.to_csv(ensure_parent(P["tables_dir"] / "benchmark_bench.csv"), index=False)
        print("\nSur le banc free5GC (rejeu des traces) :")
        print(rb.to_string(index=False))
    print(f"\ntableau : {tab} ; figure : {fd / 'fig_benchmark.png'} ; {fails} échec(s)")


if __name__ == "__main__":
    main()
