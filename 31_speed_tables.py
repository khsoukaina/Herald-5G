#!/usr/bin/env python3
"""Étape 31 : tables de vitesse par segment pour chaque politique (budget de risque par défaut).

Pour HERALD : ε_j choisi par segment (budget ρ réparti sur la ligne), préavis garanti ν_j = quantile ε_j,
vitesse plafond v_j = v0 + a_c (ν_j - t_p), bornée à [v0, v_max].
"""
import argparse

import pandas as pd

from herald.config import ensure_parent, load_config, paths, read_json
from herald.speed import build_speed_table


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--rho", type=float, help="budget de risque par tour (défaut : herald.default_rho)")
    ap.add_argument("--headway", type=float, help="intervalle entre navettes, s (défaut : sim.headway_s)")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    seg = pd.read_csv(P["segments"])
    notice = pd.read_parquet(P["notice"]) if P["notice"].exists() else None
    T_c = float(read_json(P["persistence"])["T_c_s"])
    rows = []
    for name in cfg["policies"]:
        try:
            tab = build_speed_table(cfg, name, seg, notice, T_c, rho=a.rho, headway_s=a.headway,
                                    seed=int(cfg["project"]["seed"]))
        except (KeyError, RuntimeError) as e:
            print(f"{name} : impossible ({e})")
            continue
        out = ensure_parent(P["speed_dir"] / f"{name}.csv")
        tab.to_csv(out, index=False)
        lap_time = float((tab["length"] / tab["v_cap"]).sum())
        risk = float((tab["p_deg"] * tab["eps"]).sum()) if tab["eps"].notna().any() else float("nan")
        rows.append({"policy": name, "v_cap_mean": tab["v_cap"].mean(), "v_cap_min": tab["v_cap"].min(),
                     "lap_time_free_s": lap_time, "planned_risk_per_lap": risk})
    summ = pd.DataFrame(rows)
    print(summ.to_string(index=False))
    print("\n(temps de tour « libre » = Σ longueur / plafond, sans dégradation ni alerte ; le vrai temps vient de 41/42)")
    summ.to_csv(ensure_parent(P["tables_dir"] / "speed_tables_summary.csv"), index=False)


if __name__ == "__main__":
    main()
