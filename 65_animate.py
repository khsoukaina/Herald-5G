#!/usr/bin/env python3
"""Étape 65 : animation (GIF) des navettes sur la ligne, à partir des trajectoires écrites par 64.
Ne demande pas sumo-gui : utile si la fenêtre SUMO ne s'affiche pas.

La ligne est dessinée en anneau (un tour = 360°). Rouge : segment dégradé à cet instant.
Points : navettes (vert = normal, orange = ralentie, rouge = arrêt d'urgence).

Exemple (après 64 avec les mêmes réglages) :
  python 65_animate.py --config config/berlin.yaml --rewarn on --brake-margin 1 --minutes 20
Sortie : figures/anim_<réglages>.gif
"""
import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.animation import FuncAnimation, PillowWriter  # noqa: E402

from herald.config import load_config, paths, read_json  # noqa: E402

MODE_COLOR = {"normal": "#009650", "crawl": "#F0A000", "mrm": "#E50051"}


def ring(s, L, r=1.0):
    th = np.pi / 2 - 2 * np.pi * np.asarray(s, float) / L        # départ en haut, sens horaire
    return r * np.cos(th), r * np.sin(th)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--rewarn", choices=["on", "off"], required=True)
    ap.add_argument("--brake-margin", required=True)
    ap.add_argument("--avec-moniteur", action="store_true")
    ap.add_argument("--notice", choices=["offline", "bench"], help="préavis hors ligne (défaut) ou mesurés sur le banc")
    ap.add_argument("--schedule", choices=["model", "passes"], help="calendrier modèle (défaut) ou vrais passages")
    ap.add_argument("--operator", help="avec --schedule passes : op1 ou op2 (défaut : alterné selon la graine)")
    ap.add_argument("--minutes", type=float, default=20.0, help="durée simulée à animer")
    ap.add_argument("--step", type=float, default=5.0, help="secondes simulées par image")
    ap.add_argument("--fps", type=int, default=12)
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    ia = "B5g_nef_ia_garde" if a.avec_moniteur else "B5_nef_ia"
    labels = {"S0_aucune_alerte": "1. No NEF", "B0_full": "2. Standard NEF", ia: "3. NEF + AI (NWDAF)"}
    bm = None if a.brake_margin.lower() == "none" else float(a.brake_margin)
    tag = (f"rw{a.rewarn}_bm{'none' if bm is None else f'{bm:g}'}" + ("_mon" if a.avec_moniteur else "")
           + ("_nbench" if a.notice == "bench" else "") + (f"_sp{a.operator or ''}" if a.schedule == "passes" else ""))
    EXTRA = ((["--notice", a.notice] if a.notice else []) + (["--schedule", a.schedule] if a.schedule else [])
             + (["--operator", a.operator] if a.operator else []))
    base = Path(P["results"]) / f"trajectories_{tag}"

    data = {}
    for pol in labels:
        d = base / pol
        if not (d / "trajectory.csv").exists():
            raise SystemExit(f"{d / 'trajectory.csv'} absent : lancez d'abord 64_trajectories.py avec les mêmes réglages")
        tr = pd.read_csv(d / "trajectory.csv")
        tr["tk"] = tr["t"].round().astype(int)
        data[pol] = {"tr": tr.groupby("tk"), "keys": set(tr["tk"]), "ep": pd.read_csv(d / "episodes.csv"),
                     "un": pd.read_csv(d / "unsafe_events.csv"),
                     "L": float(read_json(d / "line.json")["lap_length_m"])}
    times = np.arange(0, a.minutes * 60 + 1e-9, a.step)

    fig, axs = plt.subplots(1, len(labels), figsize=(4.2 * len(labels), 4.6))
    fig.subplots_adjust(top=0.82, bottom=0.04, wspace=0.05)

    def draw(t):
        for ax, (pol, lab) in zip(axs, labels.items()):
            D = data[pol]
            ax.cla()
            ax.set_aspect("equal")
            ax.axis("off")
            L = D["L"]
            x, y = ring(np.linspace(0, L, 400), L)
            ax.plot(x, y, color="#D9D8D6", lw=6, solid_capstyle="round")
            act = D["ep"][(D["ep"].t0 <= t) & (D["ep"].t1 > t)]
            for _, e in act.iterrows():
                xs, ys = ring(np.linspace(e.s0_m, e.s1_m, 12), L)
                ax.plot(xs, ys, color="#E50051", lw=6)
            tk = int(round(t))
            if tk in D["keys"]:
                g = D["tr"].get_group(tk)
                px, py = ring(g["s_m"], L, 1.12)
                ax.scatter(px, py, s=90, c=[MODE_COLOR.get(m, "#537992") for m in g["mode"]],
                           edgecolors="k", linewidths=0.6, zorder=3)
            n_bad = int((D["un"]["t"] <= t).sum()) if len(D["un"]) else 0
            ax.set_title(f"{lab}\nentered too fast so far: {n_bad}", fontsize=10)
            ax.set_xlim(-1.3, 1.3)
            ax.set_ylim(-1.3, 1.3)
        fig.suptitle(f"Shuttle line in SUMO ({tag}) — t = {t / 60:5.1f} min\n"
                     "red = degraded segment · green = normal · orange = slowed · red dot = emergency stop",
                     fontsize=10)

    anim = FuncAnimation(fig, draw, frames=times, interval=1000 / a.fps)
    out = Path(P["fig_dir"]) / f"anim_{tag}.gif"
    out.parent.mkdir(parents=True, exist_ok=True)
    anim.save(out, writer=PillowWriter(fps=a.fps))
    print(f"animation : {out}  ({len(times)} images)")


if __name__ == "__main__":
    main()
