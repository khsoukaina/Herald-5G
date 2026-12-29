#!/usr/bin/env python3
"""62 : comparaison À EFFICACITÉ ÉGALE. Une politique peut toujours paraître sûre en roulant lentement : rouler
toujours à v0 (B1) est très sûr et inutilisable. On compare donc les politiques à budget de temps de tour fixé :

  1. chaque politique réglable parcourt son paramètre : ρ pour S2 / B3 / B4 (budget de risque),
     latence de référence pour B2 ; B0 (pleine vitesse) et B1 (toujours v0) sont des points fixes ;
  2. budget : temps de tour ≤ B0 × (1 + iso.max_lap_overhead_pct / 100) ;
  3. pour chaque politique, on garde le réglage le plus sûr qui tient dans ce budget, puis on compare.

La conclusion tient si HERALD (B3), dans le budget, aborde moins de dégradations trop vite que B0 et que B2.

   python 62_iso_efficiency.py                    graines iso.seeds
   python 62_iso_efficiency.py --seeds 1 2        plus court
   python 62_iso_efficiency.py --budget 10 25 50  plusieurs budgets de temps de tour (%)

Sorties : results/tables/iso_efficiency.csv (une ligne par politique et par budget),
results/tables/iso_frontier.csv (tous les points), results/figures/fig_iso_frontier.png.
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from herald.config import ROOT, ensure_parent, load_config, paths  # noqa: E402

TUNED = ["S2_nef_garde", "B3_herald", "B4_herald_fleet"]
COLORS = {"S2_nef_garde": "#f2a541", "B3_herald": "#1f9e89", "B4_herald_fleet": "#1565c0",
          "B2_latency": "#7a7a7a", "B0_full": "#333333", "B1_prudent": "#d1495b",
          "B5_nef_ia": "#00AEC8", "B6_herald_ia": "#572A4B"}
EN = {"B0_full": "Standard NEF (reactive alert), full speed", "B1_prudent": "Always slow (v0 everywhere)",
      "B2_latency": "Standard NEF + latency speed rule (state of the art)",
      "B5_nef_ia": "NEF + AI (NWDAF), full speed until warned", "B6_herald_ia": "NEF + AI + HERALD speed law",
      "S2_nef_garde": "NEF + QoS monitor (guard), no AI", "B3_herald": "HERALD (monitor + NWDAF)",
      "B4_herald_fleet": "HERALD + fleet relay",
      "B6r_herald_sans_ia": "HERALD without AI (reactive alert only)",
      "B6u_herald_uniforme": "HERALD with a uniform risk budget"}
SUMO_OPTS = []


def jname(job):
    return f"{job['policy']}_s{job['seed']}" + (f"_rho{job['rho']:g}" if "rho" in job else "") \
        + (f"_lat{job['lat']:g}" if "lat" in job else "")


def run(job, config):
    name = jname(job)
    cmd = [sys.executable, str(ROOT / "41_run_closed_loop.py"), "--policy", job["policy"], "--seed", str(job["seed"]),
           "--out", f"../iso/{name}.json"]
    if "rho" in job:
        cmd += ["--rho", str(job["rho"])]
    if "lat" in job:
        cmd += ["--latency-ref", str(job["lat"])]
    if config:
        cmd += ["--config", config]
    cmd += SUMO_OPTS
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    return job, r.returncode, tail[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--seeds", type=int, nargs="*")
    ap.add_argument("--jobs", type=int)
    ap.add_argument("--budget", type=float, nargs="*", help="surcoûts de temps de tour admis, en %% de B0")
    ap.add_argument("--rewarn", choices=["on", "off"], required=True)
    ap.add_argument("--brake-margin", required=True, help="marge en m (ex. 1) ou « none »")
    ap.add_argument("--notice", choices=["offline", "bench"])
    ap.add_argument("--schedule", choices=["model", "passes"])
    ap.add_argument("--reprendre", action="store_true",
                    help="garder les runs déjà faits (MÊMES réglages SUMO) et ne lancer que les nouveaux")
    a = ap.parse_args()
    SUMO_OPTS[:] = (["--rewarn", a.rewarn] + ([] if a.brake_margin.lower() == "none" else ["--brake-margin", a.brake_margin])
                    + (["--notice", a.notice] if a.notice else []) + (["--schedule", a.schedule] if a.schedule else []))
    cfg = load_config(a.config)
    P = paths(cfg)
    ic = cfg.get("iso", {})
    seeds = a.seeds or ic.get("seeds", [1, 2, 3])
    rhos = ic.get("rhos", [0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0])
    lats = ic.get("latency_refs_s", [0.1, 0.2, 0.4, 0.8])
    budgets = a.budget or ic.get("max_lap_overhead_pct", [10, 25, 50])
    budgets = budgets if isinstance(budgets, list) else [budgets]
    tuned = [p for p in ic.get("tuned", TUNED) if p in cfg["policies"]]
    fixed = [p for p in ic.get("fixed", ["B0_full", "B1_prudent"]) if p in cfg["policies"]]
    hpol = ic.get("herald_policy", "B3_herald")
    print(f"réglables : {tuned} ; points fixes : {fixed} ; B2 : {lats} ; politique HERALD jugée : {hpol} ; "
          f"options SUMO : {' '.join(SUMO_OPTS)}")

    out_dir = Path(P["results"]) / "iso"
    out_dir.mkdir(parents=True, exist_ok=True)
    if not a.reprendre:
        for f in out_dir.glob("*.json"):
            f.unlink()
    jobs = []
    for s in seeds:
        jobs += [{"policy": p, "seed": s} for p in fixed]
        jobs += [{"policy": "B2_latency", "seed": s, "lat": x} for x in lats]
        jobs += [{"policy": p, "seed": s, "rho": r} for p in tuned for r in rhos]
    if a.reprendre:
        n_all = len(jobs)
        jobs = [j for j in jobs if not (out_dir / f"{jname(j)}.json").exists()]
        print(f"reprise : {n_all - len(jobs)} run(s) déjà faits gardés, {len(jobs)} à lancer")
    n_par = int(a.jobs or cfg["sweep"]["jobs"])
    print(f"efficacité égale : {len(jobs)} simulations ({len(seeds)} graine(s), ρ = {rhos}, latences = {lats})")
    with ThreadPoolExecutor(max_workers=n_par) as ex:
        for i, (job, code, tail) in enumerate(ex.map(lambda j: run(j, a.config), jobs), 1):
            if code != 0 or i % 10 == 0 or i == len(jobs):
                print(f"[{i}/{len(jobs)}] {'ok' if code == 0 else 'ÉCHEC'} {job} {'' if code == 0 else tail}")

    rows = [json.load(open(f, encoding="utf-8")) for f in sorted(out_dir.glob("*.json"))]
    if not rows:
        sys.exit("aucune simulation réussie : relancez une commande 41 à la main pour voir l'erreur")
    df = pd.DataFrame(rows)
    df["param"] = np.where(df["policy"] == "B2_latency", df["latency_ref_s"],
                           np.where(df["policy"].isin(tuned), df["rho"], np.nan))
    pts = (df.groupby(["policy", "param"], dropna=False)
           .agg(n=("seed", "size"), exposure_pct=("exposure", lambda x: 100 * x.mean()),
                unsafe_per_100km=("unsafe_per_100km", "mean"), mean_lap_s=("mean_lap_s", "mean"),
                false_slowdowns_per_km=("false_slowdowns_per_km", "mean"), mrm_time_s=("mrm_time_s", "mean"))
           .reset_index())
    if "B0_full" not in set(pts["policy"]):
        sys.exit("B0 absent : impossible de fixer le budget de temps de tour")
    lap0 = float(pts.loc[pts["policy"] == "B0_full", "mean_lap_s"].iloc[0])
    pts["lap_overhead_pct"] = 100 * (pts["mean_lap_s"] - lap0) / lap0
    pts.to_csv(ensure_parent(P["tables_dir"] / "iso_frontier.csv"), index=False)

    labels = dict(EN)
    res = []
    for b in budgets:
        for pol, g in pts.groupby("policy"):
            ok = g[g["lap_overhead_pct"] <= b]
            if ok.empty:
                best = g.sort_values("lap_overhead_pct").iloc[0]
                res.append({"budget_pct": b, "policy": pol, "configuration": labels.get(pol, pol), "in_budget": False,
                            "param": best["param"], "exposure_pct": best["exposure_pct"],
                            "unsafe_per_100km": best["unsafe_per_100km"], "lap_overhead_pct": best["lap_overhead_pct"]})
                continue
            best = ok.sort_values(["exposure_pct", "unsafe_per_100km"]).iloc[0]
            res.append({"budget_pct": b, "policy": pol, "configuration": labels.get(pol, pol), "in_budget": True,
                        "param": best["param"], "exposure_pct": best["exposure_pct"],
                        "unsafe_per_100km": best["unsafe_per_100km"], "lap_overhead_pct": best["lap_overhead_pct"],
                        "false_slowdowns_per_km": best["false_slowdowns_per_km"]})
    R = pd.DataFrame(res)

    def get(b, p, col):
        x = R[(R["budget_pct"] == b) & (R["policy"] == p) & R["in_budget"]]
        return float(x[col].iloc[0]) if len(x) else np.nan

    R["conclusion_tient"] = False
    for b in budgets:
        e3, e0, e2 = get(b, hpol, "exposure_pct"), get(b, "B0_full", "exposure_pct"), get(b, "B2_latency", "exposure_pct")
        holds = bool(np.isfinite(e3) and e3 < e0 and (not np.isfinite(e2) or e3 <= e2))
        R.loc[R["budget_pct"] == b, "conclusion_tient"] = holds
    R.to_csv(ensure_parent(P["tables_dir"] / "iso_efficiency.csv"), index=False)

    print(f"\nTemps de tour de référence (B0, pleine vitesse) : {lap0:.0f} s")
    for b in budgets:
        sub = R[R["budget_pct"] == b]
        print(f"\nBudget : temps de tour ≤ B0 + {b:g} %  ->  conclusion {'TIENT' if sub['conclusion_tient'].iloc[0] else 'NE TIENT PAS'}")
        for _, r in sub.iterrows():
            par = "" if pd.isna(r["param"]) else (f"latence {r['param']:g} s" if r["policy"] == "B2_latency" else f"ρ = {r['param']:g}")
            print(f"   {r['policy']:17s} {'' if r['in_budget'] else 'HORS BUDGET '}{par:16s} exposition {r['exposure_pct']:6.2f} %  "
                  f"dangereuses {r['unsafe_per_100km']:7.2f} /100 km  tour {r['lap_overhead_pct']:+6.1f} %")

    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    for pol, g in pts.groupby("policy"):
        g = g.sort_values("lap_overhead_pct")
        style = "o-" if len(g) > 1 else "s"
        ax.plot(g["lap_overhead_pct"], g["exposure_pct"], style, color=COLORS.get(pol, "#999"), ms=5,
                label=labels.get(pol, pol)[:48])
    for b in budgets:
        ax.axvline(b, color="#999", ls="--", lw=0.8)
    ax.set_xlabel("lap time above B0 (%)")
    ax.set_ylabel("degradations entered too fast (%)")
    ax.set_title("Safety at equal efficiency (lower and further left = better)", fontsize=9)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=6.5, loc="upper right")
    fig.tight_layout()
    fd = ensure_parent(Path(P["fig_dir"]) / "fig_iso_frontier.png")
    fig.savefig(fd, dpi=150)
    print(f"\ntableau : {P['tables_dir'] / 'iso_efficiency.csv'}\nfigure : {fd}")


if __name__ == "__main__":
    main()
