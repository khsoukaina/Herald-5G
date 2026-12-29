#!/usr/bin/env python3
"""Étape 28 : à partir de quelle qualité de l'IA la loi HERALD promet-elle un préavis ? (tables seulement, ~1 min)

Constat sur Berlin : avec et sans IA, HERALD a la même table de vitesse (15 ρ sur 15) : la loi est « tout ou rien »
(v0 sur les segments risqués, v_max ailleurs, sans promesse). Raison : une promesse ne permet de dépasser v0 que si le
préavis dépasse le besoin ; si trop peu de dégradations sont annoncées assez tôt, promettre coûte presque autant de
budget de risque que ne rien promettre.

Expérience (aucune simulation SUMO, aucun banc) : on remplace une part croissante des dégradations MAL annoncées par
l'IA (préavis < préavis minimal, ou aucune alerte) par des dégradations bien annoncées, avec un préavis tiré parmi
les préavis RÉELS de l'IA qui suffisaient déjà. Tout le reste est inchangé (carte de risque, budget ρ, alerte
réactive, loi de vitesse). Pour chaque niveau, on compare la table de HERALD avec IA à celle de HERALD sans IA, au même ρ :
  - gain de temps de parcours PRÉVU par la table (Σ longueur / vitesse ; pas un temps de tour simulé) ;
  - part de la ligne où un préavis est promis (ε < 1 et vitesse > v0).
Moyenne sur 5 tirages des dégradations remplacées.

  python 28_notice_sensitivity.py --config config/berlin.yaml
Sorties : tables/notice_sensitivity.csv, figures/paper/fig8_notice_sensitivity.pdf/.png
"""
import argparse
import copy
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from herald.config import ensure_parent, load_config, paths, read_json  # noqa: E402
from herald.predictor import min_lead_s, operating_theta  # noqa: E402
from herald.speed import build_speed_table  # noqa: E402


def fig_module():
    spec = importlib.util.spec_from_file_location("paperfig80", ROOT / "80_paper_figures.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def plan(cfg, pol, seg, notice, T_c, rho):
    t = build_speed_table(cfg, pol, seg, notice, T_c, rho=rho)
    L = t["length"].to_numpy(float)
    v = t["v_cap"].to_numpy(float)
    v0 = float(cfg["shuttle"]["v0"])
    vmax = float(cfg["shuttle"]["v_max"])
    eps = t["eps"].to_numpy(float)
    promised = np.isfinite(eps) & (eps < 1.0) & (v > v0 + 1e-6)
    risk = float(np.nansum(t["p_deg"].to_numpy(float) * np.where(np.isfinite(eps), eps, 0.0)))
    return {"time_s": float((L / v).sum()), "promised": float(L[promised].sum() / L.sum()),
            "fast": float(L[v >= vmax - 1e-6].sum() / L.sum()), "risk": risk}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--draws", type=int, default=5, help="tirages des dégradations remplacées, par niveau")
    ap.add_argument("--rho", type=float, nargs="*", help="ρ étudiés (défaut : ceux choisis par 62 aux trois budgets)")
    a = ap.parse_args()
    cfg = load_config(a.config)
    cfg = copy.deepcopy(cfg)
    cfg["herald"]["eps1_free"] = True
    P = paths(cfg)
    if "B6_herald_ia" not in cfg["policies"] or "B6r_herald_sans_ia" not in cfg["policies"]:
        sys.exit("ARRÊT : B6_herald_ia et B6r_herald_sans_ia doivent exister dans la configuration (/tmp/p_abl.py)")
    seg = pd.read_csv(P["segments"])
    notice = pd.read_parquet(P["notice"])
    T_c = float(read_json(P["persistence"])["T_c_s"])
    need = min_lead_s(cfg)
    th = operating_theta(cfg["herald"]["predictive_theta"], P)
    rows_pred = (notice["source"] == "predictive") & np.isclose(notice["param"].astype(float), th)
    if not rows_pred.any():
        have = sorted(notice.loc[notice["source"] == "predictive", "param"].unique())
        sys.exit(f"ARRÊT : pas d'échantillons de préavis prédictifs à θ = {th} (présents : {have})")
    idx = np.flatnonzero(rows_pred.to_numpy())
    vals = notice["notice_s"].to_numpy(float)[idx]
    good = vals >= need
    r_cur = float(good.mean())
    pool = vals[good] if good.any() else np.array([need])
    print(f"IA au θ de fonctionnement {th:g} : {good.sum()} dégradations sur {len(vals)} annoncées ≥ {need:.2f} s "
          f"à l'avance ({100 * r_cur:.1f} %) ; préavis de remplacement tirés parmi "
          f"{'ces ' + str(good.sum()) + ' préavis réels' if good.any() else 'aucun : préavis minimal exact'}")

    # ρ étudiés : ceux que 62 a choisis pour HERALD aux trois budgets
    budget_of = {}
    it = Path(P["tables_dir"]) / "iso_efficiency.csv"
    if a.rho:
        rhos = sorted(set(a.rho), reverse=True)
    elif it.exists():
        b = pd.read_csv(it)
        b = b[(b["policy"] == "B6_herald_ia") & (b["in_budget"].astype(str).str.lower() == "true")]
        for _, r in b.iterrows():
            budget_of.setdefault(float(r["param"]), float(r["budget_pct"]))
        rhos = sorted(budget_of, reverse=True)
    else:
        rhos = [4.0, 2.5, 0.5]
    if not rhos:
        sys.exit("ARRÊT : aucun ρ de HERALD dans le budget (iso_efficiency.csv) ; donnez --rho")

    levels = [r_cur] + [x for x in np.round(np.arange(0.1, 1.0001, 0.1), 2) if x > r_cur + 1e-9]
    rng = np.random.default_rng(int(cfg["project"]["seed"]))
    out = []
    for rho in rhos:
        ref = plan(cfg, "B6r_herald_sans_ia", seg, notice, T_c, rho)
        for lev in levels:
            n_up = int(round((lev - r_cur) * len(vals)))
            res = []
            for _ in range(1 if n_up <= 0 else a.draws):
                nt = notice.copy()
                if n_up > 0:
                    bad = idx[~good]
                    pick = rng.choice(bad, size=min(n_up, len(bad)), replace=False)
                    nt.iloc[pick, nt.columns.get_loc("notice_s")] = rng.choice(pool, size=len(pick), replace=True)
                res.append(plan(cfg, "B6_herald_ia", seg, nt, T_c, rho))
            R = pd.DataFrame(res)
            if (R["risk"] > rho * (1 + 1e-6) + 1e-9).any():
                print(f"ATTENTION : budget de risque dépassé à ρ = {rho:g} (contrôle interne)")
            sav = 100 * (ref["time_s"] - R["time_s"]) / ref["time_s"]
            out.append({"rho": rho, "budget_pct": budget_of.get(rho, np.nan), "recall_at_min_lead": lev,
                        "is_current": bool(np.isclose(lev, r_cur)), "time_saving_pct": float(sav.mean()),
                        "time_saving_sd": float(sav.std(ddof=1)) if len(sav) > 1 else 0.0,
                        "promised_share": float(R["promised"].mean()), "fast_share": float(R["fast"].mean()),
                        "fast_share_no_ai": ref["fast"], "time_no_ai_s": ref["time_s"], "n_draws": len(R)})
    T = pd.DataFrame(out)
    tab = ensure_parent(Path(P["tables_dir"]) / "notice_sensitivity.csv")
    T.to_csv(tab, index=False)

    for rho, g in T.groupby("rho", sort=False):
        b = budget_of.get(rho)
        print(f"\nρ = {rho:g}" + (f" (budget de temps de tour +{b:g} %)" if b is not None else "")
              + " : HERALD avec IA comparé à HERALD sans IA, même ρ")
        for _, r in g.iterrows():
            print(f"   {100 * r['recall_at_min_lead']:5.1f} % annoncées ≥ {need:.1f} s{' (IA actuelle)' if r['is_current'] else '              '}"
                  f"   gain de temps prévu {r['time_saving_pct']:5.1f} % (± {r['time_saving_sd']:.1f})"
                  f"   ligne avec préavis promis {100 * r['promised_share']:5.1f} %")
        hit = g[g["time_saving_pct"] >= 1.0]
        print("   -> " + (f"les promesses de préavis font gagner ≥ 1 % dès {100 * hit['recall_at_min_lead'].iloc[0]:.0f} % "
                          f"de dégradations bien annoncées" if len(hit) else "aucun gain ≥ 1 % dans la plage étudiée"))

    # figure (style du papier)
    m = fig_module()
    m.style()
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(m.COL, 2.2))
    colors = [m.C["herald"], m.C["ai"], m.C["guard"], m.C["lat"], m.C["slow"]]
    for i, (rho, g) in enumerate(T.groupby("rho", sort=False)):
        b = budget_of.get(rho)
        lab = (f"lap budget +{b:g} % ($\\rho$ = {rho:g})" if b is not None else f"$\\rho$ = {rho:g}")
        x, y = 100 * g["recall_at_min_lead"].to_numpy(), g["time_saving_pct"].to_numpy()
        xs, ys = m.smooth(x, y)
        ax.plot(xs, ys, color=colors[i % 5], lw=1.6, label=lab)
    ax.axvline(100 * r_cur, color=m.C["std"], ls=":", lw=0.9)
    y0, y1 = ax.get_ylim()
    ax.text(100 * r_cur + 1.0, y0 + 0.35 * (y1 - y0), "current NWDAF", rotation=90, va="bottom", ha="left",
            fontsize=6.5, color=m.C["std"])
    ax.set_xlabel(f"degradations warned $\\geq$ {need:.1f} s ahead (%)")
    ax.set_ylabel("planned travel-time saving\nat equal risk budget (%)")
    ax.grid(True)
    ax.legend(loc="upper left")
    m.save(fig, Path(P["fig_dir"]) / "paper", "fig8_notice_sensitivity")
    print(f"\ntableau : {tab}")


if __name__ == "__main__":
    main()
