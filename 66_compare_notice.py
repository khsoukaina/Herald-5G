#!/usr/bin/env python3
"""Étape 66 : même dégradation, deux mesures du préavis — hors ligne (30, ce que SUMO utilise par défaut)
et sur le banc free5GC pendant le rejeu (bench/14, définition « trace »). Vérifie que la boucle SUMO
s'appuie sur des préavis que le vrai cœur livre.

  python 66_compare_notice.py --config config/berlin.yaml
Sorties : tables/notice_offline_vs_bench.csv (une ligne par dégradation et par source),
          tables/notice_offline_vs_bench_summary.csv, figures/fig_notice_offline_vs_bench.png
"""
import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from herald.config import ensure_parent, load_config, paths  # noqa: E402
from herald.predictor import min_lead_s  # noqa: E402
from herald.speed import NEG  # noqa: E402

PAIRS = [("predictive", "predictive_bench"), ("guard", "guard")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    if not P["bench_replay"].exists():
        sys.exit("pas de préavis du banc : rejeu (11) puis bench/14_bench_summary.py corrigé")
    rp = pd.read_csv(P["bench_replay"])
    if "event_def" not in rp.columns:
        sys.exit("bench_replay_notice.csv vient de l'ancien script 14 : relancez bench/14_bench_summary.py corrigé")
    rp = rp[rp["event_def"] == "trace"]
    off = pd.read_parquet(P["notice"])
    need = min_lead_s(cfg)
    rows = []
    for src_off, src_b in PAIRS:
        o = off[off["source"] == src_off]
        b = rp[rp["source"] == src_b]
        for prm in sorted(set(np.round(o["param"].astype(float), 2)) & set(np.round(b["param"].astype(float), 2))):
            oo = o[np.isclose(o["param"], prm)].groupby("event_id")["notice_s"].first()
            bb = b[np.isclose(b["param"], prm)].groupby("event_id").agg(notice_s=("notice_s", "median"),
                                                                       cause=("cause", "first"))
            m = bb.join(oo.rename("offline_s"), how="inner").reset_index()
            m["offline_s"] = m["offline_s"].where(m["offline_s"] > NEG / 2)
            m = m.rename(columns={"notice_s": "bench_s"})
            m["source"], m["param"] = src_off, prm
            rows.append(m)
    if not rows:
        sys.exit("aucune dégradation commune entre les préavis hors ligne et ceux du banc")
    d = pd.concat(rows, ignore_index=True)
    d["diff_s"] = d["bench_s"] - d["offline_s"]
    d["ok_offline"] = d["offline_s"] >= need
    d["ok_bench"] = d["bench_s"] >= need
    tab = ensure_parent(Path(P["tables_dir"]) / "notice_offline_vs_bench.csv")
    d.to_csv(tab, index=False)
    s = (d.groupby(["source", "param"])
         .agg(degradations=("event_id", "size"),
              avertie_hors_ligne=("offline_s", lambda x: x.notna().mean()),
              avertie_banc=("bench_s", lambda x: x.notna().mean()),
              assez_tot_hors_ligne=("ok_offline", "mean"), assez_tot_banc=("ok_bench", "mean"),
              ecart_median_s=("diff_s", "median"),
              ecart_abs_p90_s=("diff_s", lambda x: x.abs().quantile(0.9)))
         .reset_index())
    s.to_csv(ensure_parent(Path(P["tables_dir"]) / "notice_offline_vs_bench_summary.csv"), index=False)
    print(f"préavis utile minimal : {need:.2f} s")
    print(s.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    both = d.dropna(subset=["offline_s", "bench_s"])
    print("\nLecture : un écart médian proche de −0,04 s (chaîne NWDAF → NEF → AF) veut dire que le banc reproduit "
          "le calcul hors ligne ; un écart de plusieurs secondes, ou beaucoup d'alertes manquées sur le banc, veut "
          "dire que SUMO doit prendre les préavis du banc (41 --notice bench).")
    print(f"{len(both)} dégradation(s) avertie(s) dans les deux mesures")

    fig, axs = plt.subplots(1, len(s), figsize=(4.6 * len(s), 4.2), squeeze=False)
    for ax, (_, r) in zip(axs[0], s.iterrows()):
        g = d[(d["source"] == r["source"]) & np.isclose(d["param"], r["param"])]
        lo = -5.0
        x = g["offline_s"].fillna(lo).clip(lower=lo)
        y = g["bench_s"].fillna(lo).clip(lower=lo)
        hi = max(5.0, float(np.nanmax([x.max(), y.max()])) + 1)
        for cause, mk in (("ul", "o"), ("rtt", "s"), ("rtt+ul", "D"), ("?", "x")):
            sel = g["cause"] == cause
            if sel.any():
                ax.scatter(x[sel], y[sel], s=18, marker=mk, alpha=0.7, label=f"cause: {cause}")
        ax.plot([lo, hi], [lo, hi], color="k", lw=0.8)
        ax.axvline(need, color="#E50051", lw=0.8, ls="--")
        ax.axhline(need, color="#E50051", lw=0.8, ls="--")
        ax.set_xlim(lo - 0.5, hi)
        ax.set_ylim(lo - 0.5, hi)
        ax.set_xlabel("offline notice (s); −5 = no alert")
        ax.set_ylabel("notice measured on free5GC (s); −5 = no alert")
        ax.set_title(f"{r['source']} ({r['param']:g}): {int(r['degradations'])} degradations", fontsize=9)
        ax.legend(fontsize=7)
    fig.suptitle(f"Same degradations, offline vs testbed notice (dashed: minimum useful notice {need:.2f} s)", fontsize=10)
    fig.tight_layout()
    out = Path(P["fig_dir"]) / "fig_notice_offline_vs_bench.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150)
    print(f"tableau : {tab}\nfigure : {out}")


if __name__ == "__main__":
    main()
