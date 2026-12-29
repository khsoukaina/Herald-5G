#!/usr/bin/env python3
"""Étape 50 : figures et tableaux du papier.

1. fig_notice_cdf.png      : distribution du préavis livré par source (traces + banc)
2. fig_bench_paths.png     : préavis mesuré sur le banc free5GC, par chemin d'alerte (épisodes)
2b. fig_bench_replay.png   : préavis mesuré sur le banc pendant le rejeu des traces, par source
3. fig_frontier.png        : exposition au risque contre temps de tour, par politique
4. fig_fleet_headway.png   : apport du préavis de flotte selon l'intervalle entre navettes
5. fig_speed_profile.png   : vitesse plafond le long de la ligne (B2, B3, B4)
6. tables/monitor_breach.csv : détection d'une rupture de contrat
"""
import argparse

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from herald.config import ensure_parent, load_config, paths  # noqa: E402

NEG = -1e9
plt.rcParams.update({"figure.dpi": 150, "font.size": 9, "axes.grid": True, "grid.alpha": 0.3})


def fig_notice(P, fig_dir):
    if not P["notice"].exists():
        return
    n = pd.read_parquet(P["notice"])
    fig, ax = plt.subplots(figsize=(5.2, 3.4))
    for (src, par), g in n.groupby(["source", "param"]):
        v = g["notice_s"].to_numpy(float)
        none = float((v <= NEG / 2).mean())
        v = np.sort(v[v > NEG / 2])
        if len(v) == 0:
            continue
        y = np.arange(1, len(v) + 1) / len(g)
        label = src if src == "reactive" else f"{src} ({par:g})"
        ax.step(v, y, where="post", label=f"{label}, no alert {none:.0%}")
    ax.axvline(0, color="k", lw=0.8)
    ax.set_xlabel("delivered notice (s); < 0: alert after the degradation")
    ax.set_ylabel("fraction of degradations")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_notice_cdf.png")
    plt.close(fig)


def fig_bench(P, fig_dir):
    if not P["bench_summary"].exists():
        return
    b = pd.read_csv(P["bench_summary"])
    if b.empty:
        return
    b["label"] = np.where(b["source"] == "emulated", "UPF monitor -> NEF, threshold " + b["fraction"].astype(str),
                          b["source"])
    groups = [(lab, -g["delay_ms"].dropna().to_numpy(float)) for lab, g in b.groupby("label")]
    groups = [(lab, g) for lab, g in groups if len(g)]
    if not groups:
        return
    fig, ax = plt.subplots(figsize=(5.2, 3.2))
    ax.boxplot([g for _, g in groups], showfliers=False)
    ax.set_xticks(range(1, len(groups) + 1), [lab for lab, _ in groups], rotation=20, ha="right")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_ylabel("notice measured on the testbed (ms)")
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_bench_paths.png")
    plt.close(fig)


def fig_bench_replay(P, fig_dir):
    if not P["bench_replay"].exists():
        return
    r = pd.read_csv(P["bench_replay"])
    if r.empty:
        return
    fig, ax = plt.subplots(figsize=(5.2, 3.4))
    for (src, par), g in r.groupby(["source", "param"]):
        v = np.sort(g["notice_s"].dropna().to_numpy(float))
        if len(v) == 0:
            continue
        y = np.arange(1, len(v) + 1) / len(g)
        ax.step(v, y, where="post", label=f"{src} ({par:g}), no alert {1 - len(v) / len(g):.0%}")
    ax.axvline(0, color="k", lw=0.8)
    ax.set_xlabel("notice measured on the testbed during replay (s)")
    ax.set_ylabel("fraction of degradations")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_bench_replay.png")
    plt.close(fig)


def fig_frontier(cl, fig_dir, h0):
    base = cl[cl["breach_at"].isna()] if "breach_at" in cl else cl
    agg = base.groupby(["policy", "rho", "headway_s", "latency_ref_s"], dropna=False).agg(
        lap=("mean_lap_s", "mean"), exp=("exposure", "mean")).reset_index()
    fig, ax = plt.subplots(figsize=(5.2, 3.6))
    for pol, g in agg[np.isclose(agg["headway_s"].astype(float), float(h0))].groupby("policy"):
        g = g.sort_values("lap")
        style = "o-" if pol.startswith(("B3", "B4")) else "s--" if pol.startswith("B2") else "D"
        ax.plot(g["lap"], 100 * g["exp"], style, label=pol, ms=4)
    ax.set_xlabel("mean lap time (s)")
    ax.set_ylabel("degradations entered too fast (%)")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_frontier.png")
    plt.close(fig)


def fig_fleet(cl, fig_dir, rho0):
    base = cl[(cl["breach_at"].isna()) & np.isclose(cl["rho"].astype(float), float(rho0))]
    sub = base[base["policy"].isin(["B3_herald", "B4_herald_fleet"])]
    if sub["headway_s"].nunique() < 2:
        return
    agg = sub.groupby(["policy", "headway_s"]).agg(lap=("mean_lap_s", "mean"), exp=("exposure", "mean")).reset_index()
    fig, ax = plt.subplots(1, 2, figsize=(7, 3))
    for pol, g in agg.groupby("policy"):
        ax[0].plot(g["headway_s"], g["lap"], "o-", label=pol)
        ax[1].plot(g["headway_s"], 100 * g["exp"], "o-", label=pol)
    ax[0].set_xlabel("headway between shuttles (s)")
    ax[0].set_ylabel("mean lap time (s)")
    ax[1].set_xlabel("headway between shuttles (s)")
    ax[1].set_ylabel("entered too fast (%)")
    ax[0].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_fleet_headway.png")
    plt.close(fig)


def fig_speed(P, fig_dir):
    fig, ax = plt.subplots(figsize=(6, 2.8))
    found = False
    for pol in ("B2_latency", "B3_herald", "B4_herald_fleet"):
        f = P["speed_dir"] / f"{pol}.csv"
        if f.exists():
            t = pd.read_csv(f)
            ax.step(t["s_start"], t["v_cap"], where="post", label=pol)
            found = True
    if not found:
        plt.close(fig)
        return
    ax.set_xlabel("position along the line (m)")
    ax.set_ylabel("speed cap (m/s)")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_speed_profile.png")
    plt.close(fig)


def table_breach(cl, P):
    if "breach_at" not in cl:
        return
    br = cl[cl["breach_at"].notna()]
    if br.empty:
        return
    cols = ["policy", "monitor", "seed", "breach_at", "breach_delta_s", "monitor_alarm_by", "detection_delay_s",
            "unsafe_after_breach", "unsafe_breach_undetected", "hits_after_breach"]
    out = ensure_parent(P["tables_dir"] / "monitor_breach.csv")
    br[[c for c in cols if c in br]].to_csv(out, index=False)
    print(br[[c for c in cols if c in br]].to_string(index=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    fig_dir = P["fig_dir"]
    fig_dir.mkdir(parents=True, exist_ok=True)
    fig_notice(P, fig_dir)
    fig_bench(P, fig_dir)
    fig_bench_replay(P, fig_dir)
    fig_speed(P, fig_dir)
    if P["cl_summary"].exists():
        cl = pd.read_csv(P["cl_summary"])
        if not cl.empty:
            for c in ("breach_at", "latency_ref_s", "rho", "headway_s"):
                if c not in cl:
                    cl[c] = np.nan
            fig_frontier(cl, fig_dir, cfg["sim"]["headway_s"])
            fig_fleet(cl, fig_dir, cfg["herald"]["default_rho"])
            table_breach(cl, P)
    print(f"figures : {fig_dir}")


if __name__ == "__main__":
    main()
