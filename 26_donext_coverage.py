#!/usr/bin/env python3
"""26 : DoNext H-Bahn, couverture du RTT par passage et ce qu'elle permet (lecture seule, quelques secondes).

Le RTT n'est connu qu'aux instants de ping (tenu 5 s ensuite). Selon les sessions, le pas des pings est d'environ 7 s
ou d'environ 21 s : le début d'une dégradation n'est alors connu qu'à ± un pas près. Ce script montre, pour plusieurs
seuils de couverture, combien de passages et de dégradations resteraient, et si les contrôles de run_dataset.sh
passeraient (≥ 50 dégradations, ≥ 20 en validation), avec le MÊME découpage dans le temps que 21 et 22.
Rien n'est modifié.

  python 26_donext_coverage.py
"""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("donext25", ROOT / "25_donext.py")
dn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dn)
from herald.config import load_config  # noqa: E402


def split(passes: pd.DataFrame, test_frac: float, val_frac: float) -> pd.Series:
    """Même règle que traces.split_runs (21) puis 22 : test = derniers passages, validation = derniers d'entraînement."""
    p = passes.sort_values("t0")
    runs = list(p.index)
    lab = pd.Series("fit", index=runs)
    if len(runs) < 2:
        return lab
    n_test = max(1, int(round(test_frac * len(runs))))
    lab.iloc[-n_test:] = "test"
    train = runs[:-n_test]
    n_val = max(1, int(round(len(train) * val_frac)))
    lab.loc[train[-n_val:]] = "val"
    return lab


def main():
    cfg = load_config(str(ROOT / "config" / "donext.yaml"))
    req = cfg["requirement"]
    thr_rtt, thr_ul, min_bad = float(req["rtt_ms"]), req.get("ul_mbps"), float(req.get("min_bad_s", 1.0))
    test_frac = float(cfg["traces"]["test_fraction"])
    val_frac = float(cfg["predictor"].get("validation_fraction", 0.25))
    min_val = int(cfg["predictor"].get("min_validation_events", 20))
    files = [ROOT / f for f in cfg["traces"]["files"]]
    d = pd.concat([pd.read_csv(f) for f in files], ignore_index=True).sort_values(["run_id", "t"]).reset_index(drop=True)

    rows = []
    for rid, g in d.groupby("run_id", sort=False):
        r = g["rtt_ms"].to_numpy(float)
        ok = np.isfinite(r)
        prev_ok = np.r_[False, ok[:-1]]
        prev_r = np.r_[np.nan, r[:-1]]
        new = ok & (~prev_ok | (r != prev_r))                     # un nouveau ping = une nouvelle valeur tenue
        n_ping = int(new.sum())
        ev = dn.preview_events(g, thr_rtt, thr_ul, min_bad)
        rows.append({"run_id": rid, "t0": float(g["t"].min()), "dur_s": len(g), "rtt_cov": float(ok.mean()),
                     "ping_step_s": len(g) / n_ping if n_ping else np.inf, "events": ev["events"],
                     "events_rtt": ev["events_rtt"], "events_ul": ev["events_ul"]})
    R = pd.DataFrame(rows).set_index("run_id")
    q = R["ping_step_s"].replace(np.inf, np.nan).quantile([0.1, 0.25, 0.5, 0.75, 0.9])
    print(f"{len(R)} passages ; pas des pings par passage : p10 {q[0.1]:.1f} s, p25 {q[0.25]:.1f} s, médiane {q[0.5]:.1f} s, "
          f"p75 {q[0.75]:.1f} s, p90 {q[0.9]:.1f} s")
    print(f"   passages à ≤ 9 s : {(R['ping_step_s'] <= 9).mean():.0%} ; entre 9 et 15 s : "
          f"{((R['ping_step_s'] > 9) & (R['ping_step_s'] <= 15)).mean():.0%} ; > 15 s : {(R['ping_step_s'] > 15).mean():.0%}")
    print(f"   RTT présent : médiane {R['rtt_cov'].median():.0%} des secondes d'un passage")
    print(f"\nrègle des contrôles : ≥ 50 dégradations au total et ≥ {min_val} en validation "
          f"(test = {test_frac:.0%} derniers passages, validation = {val_frac:.0%} des passages d'entraînement restants)")
    print(f"{'passages gardés':34s} {'n':>5s} {'pas méd.':>8s} {'RTT prés.':>9s} {'dégr.':>6s} {'valid.':>6s} "
          f"{'test':>5s} {'/100 pass.':>10s}  contrôles")
    subsets = [("tous", R.index)]
    subsets += [(f"RTT présent ≥ {c:.0%} des secondes", R.index[R["rtt_cov"] >= c]) for c in (0.5, 0.6, 0.7, 0.8)]
    subsets += [(f"pas des pings ≤ {s:g} s", R.index[R["ping_step_s"] <= s]) for s in (8, 10, 15)]
    for name, idx in subsets:
        S = R.loc[idx]
        if len(S) < 2:
            print(f"{name:34s} {len(S):5d}  trop peu de passages")
            continue
        lab = split(S, test_frac, val_frac)
        n_ev = int(S["events"].sum())
        n_val = int(S.loc[lab[lab == "val"].index, "events"].sum())
        n_test = int(S.loc[lab[lab == "test"].index, "events"].sum())
        ok = n_ev >= 50 and n_val >= min_val
        print(f"{name:34s} {len(S):5d} {S['ping_step_s'].median():7.1f}s {S['rtt_cov'].median():8.0%} {n_ev:6d} {n_val:6d} "
              f"{n_test:5d} {100 * n_ev / len(S):10.1f}  {'PASSENT' if ok else 'ÉCHOUENT'}")
    print("\naperçu : 21 recompte après projection sur la ligne (écart de quelques dégradations possible)")


if __name__ == "__main__":
    main()
