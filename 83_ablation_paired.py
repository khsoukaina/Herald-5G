#!/usr/bin/env python3
"""Étape 83 : ablation APPARIÉE par graine, sur les runs de 62 (results/<jeu>/iso/*.json).

Même graine = même tirage des dégradations et du trafic ; avec et sans IA, HERALD a la même table de vitesse
(vérifié par run_eps1_fix.sh) : la différence B6 − B6r ne mesure donc que les alertes de l'IA en route.
Comparaisons, à chaque ρ :
  B6  − B6r  apport de l'IA (NWDAF) à HERALD
  B6r − B0   apport de la carte de risque et de l'allocation, sans IA
  B6  − B5   apport de la loi de vitesse à l'IA
Intervalle de Student apparié à 95 %, test t apparié, nombre de graines où la différence est négative ;
puis un décompte (sans valeur p) sur toutes les paires (ρ, graine) de B6 − B6r.

  python 83_ablation_paired.py --config config/berlin.yaml
Sortie : tables/ablation_paired.csv (et .tex pour le papier, aux ρ de fonctionnement)
"""
import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from herald.config import ensure_parent, load_config, paths

warnings.filterwarnings("ignore", category=RuntimeWarning)

PAIRS = [("B6_herald_ia", "B6r_herald_sans_ia", "AI on HERALD"),
         ("B6r_herald_sans_ia", "B0_full", "risk map, no AI"),
         ("B6_herald_ia", "B5_nef_ia", "speed law on AI")]


def paired(x, y):
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[np.isfinite(d)]
    n = len(d)
    if n < 2:
        return dict(n=n, mean=np.nan, lo=np.nan, hi=np.nan, p=np.nan, neg=int((d < 0).sum()))
    m, se = d.mean(), d.std(ddof=1) / np.sqrt(n)
    h = stats.t.ppf(0.975, n - 1) * se
    p = float(stats.ttest_1samp(d, 0.0).pvalue) if se > 0 else (0.0 if m != 0 else 1.0)
    return dict(n=n, mean=m, lo=m - h, hi=m + h, p=p, neg=int((d < 0).sum()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    res = Path(P["results"])
    files = sorted((res / "iso").glob("*.json"))
    if not files:
        raise SystemExit(f"aucun run dans {res / 'iso'} : lancez d'abord 62_iso_efficiency.py")
    df = pd.DataFrame([json.load(open(f, encoding="utf-8")) for f in files])
    df["exp_pct"] = 100 * df["exposure"]
    lap0 = float(df.loc[df["policy"] == "B0_full", "mean_lap_s"].mean())
    df["lap_pct"] = 100 * df["mean_lap_s"] / lap0
    if "warned_share" not in df:
        df["warned_share"] = np.nan
    # 41 écrit un ρ dans CHAQUE run (ρ par défaut pour B0, B5...) : on classe par politique, comme 62
    tuned_pols = set(cfg.get("iso", {}).get("tuned", []))
    tuned = df[df["policy"].isin(tuned_pols)]
    fixed = df[~df["policy"].isin(tuned_pols)]
    rhos = sorted(tuned["rho"].astype(float).unique())
    op = res / "tables" / "rho_operating.txt"
    rho_op = float(op.read_text().strip()) if op.exists() else None

    def series(pol, rho):
        src = tuned[(tuned["policy"] == pol) & np.isclose(tuned["rho"].astype(float), rho)] if pol in tuned_pols \
            else fixed[fixed["policy"] == pol]
        return src.drop_duplicates("seed", keep="last").set_index("seed")

    rows = []
    for rho in rhos:
        for p1, p2, what in PAIRS:
            s1, s2 = series(p1, rho), series(p2, rho)
            seeds = sorted(set(s1.index) & set(s2.index))
            if len(seeds) < 2:
                continue
            e = paired(s1.loc[seeds, "exp_pct"], s2.loc[seeds, "exp_pct"])
            l = paired(s1.loc[seeds, "lap_pct"], s2.loc[seeds, "lap_pct"])
            rows.append({"rho": rho, "comparison": f"{p1} - {p2}", "what": what, "n_seeds": e["n"],
                         "exp_a_pct": s1.loc[seeds, "exp_pct"].mean(), "exp_b_pct": s2.loc[seeds, "exp_pct"].mean(),
                         "d_exp_pts": e["mean"], "d_exp_lo": e["lo"], "d_exp_hi": e["hi"], "p_paired_t": e["p"],
                         "seeds_lower": e["neg"], "d_lap_pct_of_B0": l["mean"],
                         "d_warned_pts": 100 * (s1.loc[seeds, "warned_share"].mean() - s2.loc[seeds, "warned_share"].mean())})
    T = pd.DataFrame(rows)
    if T.empty:
        raise SystemExit("aucune paire complète (B6, B6r, B5, B0 avec les mêmes graines)")
    out = ensure_parent(Path(P["tables_dir"]) / "ablation_paired.csv")
    T.to_csv(out, index=False)

    for (cmp_, what), g in T.groupby(["comparison", "what"], sort=False):
        print(f"\n{cmp_}  ({what}) : différence d'exposition en points, IC 95 % apparié sur les graines")
        for _, r in g.iterrows():
            mark = "  <- ρ de fonctionnement" if rho_op is not None and np.isclose(r["rho"], rho_op) else ""
            print(f"   ρ = {r['rho']:<5g} {r['exp_a_pct']:6.2f} % vs {r['exp_b_pct']:6.2f} %  Δ {r['d_exp_pts']:+6.2f} "
                  f"[{r['d_exp_lo']:+6.2f} ; {r['d_exp_hi']:+6.2f}]  p = {r['p_paired_t']:.3g}  "
                  f"plus bas pour {int(r['seeds_lower'])}/{int(r['n_seeds'])} graines  Δ tour {r['d_lap_pct_of_B0']:+5.1f} %  "
                  f"Δ prévenues {r['d_warned_pts']:+5.1f} pts{mark}")

    # décompte sur toutes les paires (ρ, graine) : apport de l'IA à HERALD
    d_all = []
    for rho in rhos:
        s1, s2 = series("B6_herald_ia", rho), series("B6r_herald_sans_ia", rho)
        seeds = sorted(set(s1.index) & set(s2.index))
        d_all += list(s1.loc[seeds, "exp_pct"].to_numpy() - s2.loc[seeds, "exp_pct"].to_numpy())
    d_all = np.asarray(d_all, float)
    nz = d_all[np.abs(d_all) > 1e-9]
    if len(nz):          # décompte seulement : les paires d'une même graine ne sont pas indépendantes (pas de p)
        k = int((nz < 0).sum())
        print(f"\ncohérence, B6 − B6r sur toutes les paires (ρ, graine) : IA meilleure dans {k}/{len(nz)} paires "
              f"non nulles ({len(d_all) - len(nz)} égalités) ; indicatif, à citer : l'IC apparié au ρ de fonctionnement")
    print(f"\ntableau : {out}")

    # tableau LaTeX aux trois budgets (ρ choisis par 62)
    it = res / "tables" / "iso_efficiency.csv"
    if it.exists():
        best = pd.read_csv(it)
        best = best[(best["policy"] == "B6_herald_ia") & (best["in_budget"].astype(str).str.lower() == "true")]
        keep = sorted(set(best["param"].dropna().astype(float)))
        S = T[T["rho"].isin(keep)] if keep else T
        lines = [r"\begin{tabular}{llrr}", r"\toprule",
                 r"$\rho$ & comparison & $\Delta$ exposure (pts) [95\% CI] & $p$ \\", r"\midrule"]
        for _, r in S.iterrows():
            lines.append(f"{r['rho']:g} & {r['what']} & {r['d_exp_pts']:+.1f} [{r['d_exp_lo']:+.1f}; {r['d_exp_hi']:+.1f}] "
                         f"& {r['p_paired_t']:.2g} \\\\")
        lines += [r"\bottomrule", r"\end{tabular}"]
        tex = ensure_parent(Path(P["tables_dir"]) / "paper" / "tab_ablation_paired.tex")
        tex.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"LaTeX : {tex}")


if __name__ == "__main__":
    main()
