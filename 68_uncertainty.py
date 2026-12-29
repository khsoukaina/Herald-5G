#!/usr/bin/env python3
"""Étape 68 : intervalles de confiance à 95 % pour les deux chiffres du papier.

1. Modèle IA (test) : part des dégradations annoncées ≥ préavis minimal et avance médiane, au θ* de
   fonctionnement, avec un bootstrap par PASSAGE (les dégradations d'un même passage ne sont pas indépendantes).
2. SUMO (63) : moyenne par scénario sur les graines, intervalle de Student, différence APPARIÉE par graine
   entre « NEF + IA » et « NEF standard », et nombre de graines nécessaire pour ±5 points.

  python 68_uncertainty.py --config config/berlin.yaml --bench3 rwon_bm1
Sortie : tables/uncertainty.csv
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from herald.config import ensure_parent, load_config, paths
from herald.predictor import min_lead_s, operating_theta


def t_ci(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 2:
        return np.nan, np.nan, np.nan
    m, se = x.mean(), x.std(ddof=1) / np.sqrt(len(x))
    h = stats.t.ppf(0.975, len(x) - 1) * se
    return m, m - h, m + h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--bench3", default="rwon_bm1", help="suffixe du dossier results/.../bench3_<suffixe>")
    ap.add_argument("--boot", type=int, default=5000)
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    rng = np.random.default_rng(int(cfg["project"]["seed"]))
    out = []

    # --- 1. modèle, bootstrap par passage ------------------------------------------------------
    need = min_lead_s(cfg)
    th = operating_theta(cfg["nwdaf"]["theta"], P)
    al = pd.read_csv(P["pred_alarms"])
    al = al[np.isclose(al["theta"], th)]
    ev = pd.read_parquet(P["events"])[["event_id", "run_id"]]
    d = al.merge(ev, on="event_id")
    d["ok"] = d["notice_raw_s"] >= need
    runs = d["run_id"].unique()
    by = {r: g for r, g in d.groupby("run_id")}
    rec, med = [], []
    for _ in range(a.boot):
        g = pd.concat([by[r] for r in rng.choice(runs, len(runs), replace=True)])
        rec.append(g["ok"].mean())
        med.append(g.loc[g["ok"], "notice_raw_s"].median())
    r0, m0 = d["ok"].mean(), d.loc[d["ok"], "notice_raw_s"].median()
    q = lambda v: np.nanpercentile(v, [2.5, 97.5])  # noqa: E731
    print(f"Modèle (test, θ* = {th:g}, {len(runs)} passages, {len(d)} dégradations) :")
    print(f"  annoncées ≥ {need:.2f} s : {r0:.1%}  [IC 95 % {q(rec)[0]:.1%} ; {q(rec)[1]:.1%}]")
    print(f"  avance médiane des annoncées : {m0:.1f} s  [IC 95 % {q(med)[0]:.1f} ; {q(med)[1]:.1f}]")
    out += [{"bloc": "modele_test", "mesure": f"annoncees_>={need:.2f}s", "valeur": r0, "ic_bas": q(rec)[0],
             "ic_haut": q(rec)[1], "n": len(runs)},
            {"bloc": "modele_test", "mesure": "avance_mediane_s", "valeur": m0, "ic_bas": q(med)[0],
             "ic_haut": q(med)[1], "n": len(runs)}]

    # --- 2. SUMO, 3 scénarios ------------------------------------------------------------------
    bd = Path(P["results"]) / f"bench3_{a.bench3}"
    rows = [json.load(open(f, encoding="utf-8")) for f in sorted(bd.glob("*.json"))]
    if rows:
        b = pd.DataFrame(rows)
        print(f"\nSUMO ({bd.name}, {b['seed'].nunique()} graines) :")
        for pol, g in b.groupby("policy"):
            for col, lab, k in (("exposure", "abordées trop vite (%)", 100), ("mean_lap_s", "temps de tour (s)", 1)):
                m, lo, hi = t_ci(k * g[col])
                print(f"  {pol:18s} {lab:24s} {m:7.1f}  [IC 95 % {lo:.1f} ; {hi:.1f}]")
                out.append({"bloc": "sumo", "mesure": f"{pol}:{col}", "valeur": m, "ic_bas": lo, "ic_haut": hi,
                            "n": len(g)})
        ia = next((p for p in ("B5_nef_ia", "B5g_nef_ia_garde") if p in set(b["policy"])), None)
        have = set(b["policy"])
        pairs = [(x, y) for x, y in ((ia, "B0_full"), ("B6_herald_ia", "B0_full"), ("B6_herald_ia", ia))
                 if x in have and y in have]
        for x, y in pairs:
            for col, k, unit, lab in (("exposure", 100, "points", "trop vite"), ("mean_lap_s", 1, "s", "tour")):
                w = b.pivot_table(index="seed", columns="policy", values=col)
                diff = (k * (w[x] - w[y])).dropna()
                m_, lo, hi = t_ci(diff)
                pv = stats.ttest_rel(w[x], w[y], nan_policy="omit").pvalue
                print(f"  différence appariée {x} − {y} ({lab}) : {m_:+.1f} {unit}  [IC 95 % {lo:+.1f} ; {hi:+.1f}] ;"
                      f" p = {pv:.2g}")
                out.append({"bloc": "sumo", "mesure": f"diff_{x}-{y}:{col}", "valeur": m_, "ic_bas": lo,
                            "ic_haut": hi, "n": len(diff)})
    else:
        print(f"\n(pas de résultats SUMO dans {bd})")
    tab = ensure_parent(Path(P["tables_dir"]) / "uncertainty.csv")
    pd.DataFrame(out).to_csv(tab, index=False)
    print(f"tableau : {tab}")


if __name__ == "__main__":
    main()
