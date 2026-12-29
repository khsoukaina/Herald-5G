#!/usr/bin/env python3
"""82 : mêmes chiffres clés, côte à côte, pour chaque jeu de données (Berlin V2X LTE, DoNext 5G, ...).
Ne lance rien : lit les tableaux déjà produits par 21, 22, le banc (14), 62 et 63 pour chaque configuration.
    python 82_cross_dataset.py --configs config/berlin.yaml config/donext.yaml
Sortie : results/cross/tab_datasets.tex et tab_datasets.csv, et le tableau à l'écran.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from herald.config import ROOT, load_config, paths
from herald.predictor import min_lead_s

LABEL = {"berlin": "Berlin V2X (LTE)", "donext": "DoNext H-Bahn (5G NSA)"}


def num(x, fmt="{:.1f}", none="--"):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return none
    return fmt.format(x) if np.isfinite(x) else none


def one(cfg_path: str) -> dict:
    cfg = load_config(cfg_path)
    P = paths(cfg)
    T = Path(P["tables_dir"])
    name = Path(cfg_path).stem
    r = {"dataset": LABEL.get(name, name)}
    try:
        seg = pd.read_csv(P["segments"])
        r["line_m"] = float(seg["s_end"].max())
    except Exception:  # noqa: BLE001
        pass
    if P["runs"].exists():
        r["passes"] = int(pd.read_csv(P["runs"]).shape[0])
    if P["events"].exists():
        r["degradations"] = int(pd.read_parquet(P["events"]).shape[0])
    need = min_lead_s(cfg)
    ms = T / "model_selection.csv"
    if ms.exists():
        s = pd.read_csv(ms)
        w = s.loc[s["recall_at_budget"].idxmax()]
        r.update({"model": w["model"], "warned_val_pct": 100 * w["recall_at_budget"],
                  "warned_test_pct": 100 * w.get("recall_test", np.nan), "lead_s": w.get("lead_median_test_s", np.nan),
                  "fa_km": w.get("fa_per_km_test", np.nan)})
    bn = T / "bench_replay_notice.csv"
    if bn.exists():
        b = pd.read_csv(bn)
        for src, key in (("predictive_bench", "nwdaf"), ("reactive_bench", "reactive")):
            g = b[b["source"] == src]
            if len(g):
                r[f"{key}_warned_pct"] = 100 * float(g["warned"].iloc[0])
                r[f"{key}_early_pct"] = 100 * float(g["positive"].iloc[0])
    iso = T / "iso_efficiency.csv"
    if iso.exists():
        t = pd.read_csv(iso)
        sub = t[t["budget_pct"] == t["budget_pct"].min()]
        r["budget_pct"] = float(sub["budget_pct"].iloc[0]) if len(sub) else np.nan
        for p, key in (("B0_full", "exp_nef"), ("B2_latency", "exp_lat"), ("B5_nef_ia", "exp_ai"),
                       ("B6_herald_ia", "exp_herald"), ("B6r_herald_sans_ia", "exp_herald_noai"),
                       ("B6u_herald_uniforme", "exp_herald_unif")):
            g = sub[(sub["policy"] == p) & sub["in_budget"]]
            if len(g):
                r[key] = float(g["exposure_pct"].iloc[0])
                if p == "B6_herald_ia":
                    r["rho"], r["lap_herald_pct"] = float(g["param"].iloc[0]), float(g["lap_overhead_pct"].iloc[0])
    sm = Path(cfg["project"]["data_dir"])
    sj = (ROOT / sm / "raw" / "donext_summary.json")
    if sj.exists() and name == "donext":
        j = json.loads(sj.read_text())
        r["share_5g_pct"] = 100 * float(j.get("share_5g", np.nan))
        r["ping_step_s"] = float(j.get("ping_step_s", np.nan))
    return r


ROWS = [("line_m", "Line length (m)", "{:.0f}"), ("passes", "Passes", "{:.0f}"),
        ("degradations", "Degradations", "{:.0f}"), ("share_5g_pct", "Time in 5G (\\%)", "{:.0f}"),
        ("ping_step_s", "Ping step (s)", "{:.1f}"),
        ("warned_test_pct", "AI warned $\\geq$ min. notice, test (\\%)", "{:.0f}"),
        ("lead_s", "AI median lead (s)", "{:.1f}"), ("fa_km", "AI false alarms / km", "{:.2f}"),
        ("nwdaf_warned_pct", "Bench: NWDAF warned (\\%)", "{:.0f}"),
        ("nwdaf_early_pct", "Bench: NWDAF before onset (\\%)", "{:.0f}"),
        ("reactive_early_pct", "Bench: reactive before onset (\\%)", "{:.0f}"),
        ("exp_nef", "Too fast: standard NEF (\\%)", "{:.1f}"), ("exp_lat", "Too fast: latency rule (\\%)", "{:.1f}"),
        ("exp_ai", "Too fast: NEF + AI (\\%)", "{:.1f}"), ("exp_herald", "Too fast: HERALD (\\%)", "{:.1f}"),
        ("exp_herald_noai", "Too fast: HERALD without AI (\\%)", "{:.1f}"),
        ("exp_herald_unif", "Too fast: HERALD uniform budget (\\%)", "{:.1f}"),
        ("lap_herald_pct", "HERALD lap overhead (\\%)", "{:+.1f}"), ("rho", "HERALD $\\rho$", "{:g}")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", nargs="+", default=["config/berlin.yaml", "config/donext.yaml"])
    a = ap.parse_args()
    R = [one(c) for c in a.configs if (ROOT / c).exists() or Path(c).exists()]
    out = ROOT / "results" / "cross"
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(R).to_csv(out / "tab_datasets.csv", index=False)
    b = next((r.get("budget_pct") for r in R if r.get("budget_pct") is not None), 10)
    tex = ["\\begin{tabular}{l" + "r" * len(R) + "}", "\\toprule", " & " + " & ".join(r["dataset"] for r in R) + " \\\\",
           "\\midrule"]
    for k, lab, fmt in ROWS:
        if any(k in r for r in R):
            tex.append(lab + " & " + " & ".join(num(r.get(k), fmt) for r in R) + " \\\\")
    tex += ["\\bottomrule", "\\end{tabular}", f"% same requirement, model family, speed law and lap budget (+{b:g}\\%)"]
    (out / "tab_datasets.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")
    w = max(len(lab) for _, lab, _ in ROWS)
    print(f"{'':{w}s}  " + "  ".join(f"{r['dataset']:>24s}" for r in R))
    for k, lab, fmt in ROWS:
        if any(k in r for r in R):
            print(f"{lab.replace(chr(92), ''):{w}s}  " + "  ".join(f"{num(r.get(k), fmt):>24s}" for r in R))
    print(f"\n-> {out / 'tab_datasets.tex'}")


if __name__ == "__main__":
    main()
