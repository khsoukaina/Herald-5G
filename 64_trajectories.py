#!/usr/bin/env python3
"""Étape 64 : trace ce que font les navettes dans SUMO pour les 3 scénarios (diagramme espace-temps).

Une courte simulation par scénario (peu de tours, peu de navettes), puis une figure : position sur la ligne
en fonction du temps, couleur = vitesse, rectangles rouges = dégradations actives, croix = segment abordé trop vite.

Exemple :
  python 64_trajectories.py --config config/berlin.yaml --rewarn on --brake-margin 1
Sortie : figures/fig_trajectories_<réglages>.png (+ les CSV dans results/.../trajectories_<réglages>/)
"""
import argparse
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from herald.config import ROOT, load_config, paths, read_json  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--rewarn", choices=["on", "off"], required=True)
    ap.add_argument("--brake-margin", required=True, help="marge en m (ex. 1) ou « none »")
    ap.add_argument("--avec-moniteur", action="store_true")
    ap.add_argument("--avec-herald", action="store_true", help="ajoute le scénario 4 : NEF + IA + loi HERALD")
    ap.add_argument("--rho", type=float, help="ρ de fonctionnement de HERALD (celui choisi par 62)")
    ap.add_argument("--notice", choices=["offline", "bench"], help="préavis hors ligne (défaut) ou mesurés sur le banc")
    ap.add_argument("--schedule", choices=["model", "passes"], help="calendrier modèle (défaut) ou vrais passages")
    ap.add_argument("--operator", help="avec --schedule passes : op1 ou op2 (défaut : alterné selon la graine)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--laps", type=int, default=3)
    ap.add_argument("--shuttles", type=int, default=2)
    ap.add_argument("--plot-only", action="store_true", help="refaire la figure sans relancer SUMO")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    ia = "B5g_nef_ia_garde" if a.avec_moniteur else "B5_nef_ia"
    labels = {"S0_aucune_alerte": "1. No NEF", "B0_full": "2. Standard NEF", ia: "3. NEF + AI (NWDAF)"}
    if a.avec_herald:
        labels["B6_herald_ia"] = "4. NEF + AI + HERALD"
    bm = None if a.brake_margin.lower() == "none" else float(a.brake_margin)
    tag = (f"rw{a.rewarn}_bm{'none' if bm is None else f'{bm:g}'}" + ("_mon" if a.avec_moniteur else "")
           + ("_nbench" if a.notice == "bench" else "") + (f"_sp{a.operator or ''}" if a.schedule == "passes" else ""))
    EXTRA = ((["--notice", a.notice] if a.notice else []) + (["--schedule", a.schedule] if a.schedule else [])
             + (["--operator", a.operator] if a.operator else []) + (["--rho", str(a.rho)] if a.rho is not None else []))
    tag += ("_herald" if a.avec_herald else "") + (f"_rho{a.rho:g}" if a.rho is not None else "")
    base = Path(P["results"]) / f"trajectories_{tag}"

    if not a.plot_only:
        for pol in labels:
            cmd = [sys.executable, str(ROOT / "41_run_closed_loop.py"), "--policy", pol, "--seed", str(a.seed),
                   "--laps", str(a.laps), "--shuttles", str(a.shuttles), "--rewarn", a.rewarn,
                   "--traj", str(base / pol), "--out", f"../trajectories_{tag}/{pol}.json"]
            if bm is not None:
                cmd += ["--brake-margin", str(bm)]
            if a.config:
                cmd += ["--config", a.config]
            cmd += EXTRA
            print(f"{labels[pol]} …", flush=True)
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
            if r.returncode != 0:
                sys.exit(f"échec de 41 pour {pol} :\n{(r.stdout + r.stderr)[-1500:]}")

    fig, axs = plt.subplots(len(labels), 1, figsize=(12, 3.2 * len(labels)), sharex=True, sharey=True)
    vmax = float(cfg["shuttle"]["v_max"])
    sc = None
    for ax, (pol, lab) in zip(axs, labels.items()):
        d = base / pol
        tr = pd.read_csv(d / "trajectory.csv")
        ep = pd.read_csv(d / "episodes.csv")
        un = pd.read_csv(d / "unsafe_events.csv")
        L = float(read_json(d / "line.json")["lap_length_m"])
        for _, e in ep.iterrows():
            ax.add_patch(Rectangle((e.t0 / 60, e.s0_m / 1000), (e.t1 - e.t0) / 60, (e.s1_m - e.s0_m) / 1000,
                                   color="#E50051", alpha=0.25, lw=0))
        sc = ax.scatter(tr.t / 60, tr.s_m / 1000, c=tr.v, s=2, cmap="viridis", vmin=0, vmax=vmax)
        if len(un):
            xs, ys = [], []
            for _, u in un.iterrows():
                near = tr[(tr.vid == u.vid) & ((tr.t - u.t).abs() <= 1.0)]
                if len(near):
                    xs.append(u.t / 60)
                    ys.append(near.s_m.iloc[0] / 1000)
            ax.scatter(xs, ys, marker="x", s=40, color="#E50051", lw=1.5, label="entered too fast")
            ax.legend(loc="upper right", fontsize=8)
        n_hit = len(un)
        ax.set_title(f"{lab}: {n_hit} degraded segment(s) entered too fast", fontsize=9, loc="left")
        ax.set_ylabel("position along the line (km)")
        ax.set_ylim(0, L / 1000)
        ax.grid(alpha=0.2)
    axs[-1].set_xlabel("time (min)")
    fig.colorbar(sc, ax=axs, label="speed (m/s)", shrink=0.6)
    fig.suptitle(f"Shuttles in SUMO, seed {a.seed} ({tag}) — red: active degradation", fontsize=10)
    out = Path(P["fig_dir"]) / f"fig_trajectories_{tag}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=140, bbox_inches="tight")
    print(f"figure : {out}")


if __name__ == "__main__":
    main()
