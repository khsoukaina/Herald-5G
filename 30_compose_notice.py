#!/usr/bin/env python3
"""Étape 30 : préavis livré par chaque source, pour chaque dégradation des passages de test.

- réactive : alerte au seuil normal. Délai natif mesuré s'il existe, sinon détection (moniteur émulé)
  + maillons SBI de la chaîne « reactive ». Préavis = - délai (toujours négatif ou nul).
- seuil de garde g : instant où la trace franchit g × exigence (montée progressive) avant la dégradation,
  moins la détection et la chaîne « guard_chain ». Peut être positif.
- prédictive θ : alerte du prédicteur (22) moins la chaîne « predictive ».
- flotte : simulée dans la boucle fermée (dépend de l'intervalle entre navettes), pas ici.
Chaque échantillon garde sa provenance ; « fallback » signale une valeur de secours.
"""
import argparse

import numpy as np
import pandas as pd

from herald.config import ensure_parent, load_config, paths, write_json
from herald.delays import DelayModel
from herald import traces as tr

NEG = -1e9


def guard_onset(t, cond, t_d, W, prev_end=-np.inf):
    """Début de la montée continue au-dessus du seuil de garde qui précède t_d (au plus W secondes).
    Si la montée a commencé avant la fin de la dégradation précédente, le moniteur n'émet pas de nouvelle
    alerte : on renvoie t_d (aucun préavis), comme le compte le banc (bench/14)."""
    k = np.searchsorted(t, t_d, side="left") - 1
    t_c = t_d
    while k >= 0 and cond[k] and t_d - t[k] <= W:
        if t[k] < prev_end:
            return t_d
        t_c = t[k]
        k -= 1
    return t_c


def rising_edges(t, cond, min_s):
    edges, i, n = [], 0, len(cond)
    while i < n:
        if cond[i] and (i == 0 or not cond[i - 1]):
            j = i
            while j + 1 < n and cond[j + 1]:
                j += 1
            if t[j] - t[i] >= min_s or j == n - 1:
                edges.append(t[i])
            i = j + 1
        else:
            i += 1
    return np.asarray(edges, float)


def path_km(g):
    step = np.hypot(np.diff(g["x"].to_numpy()), np.diff(g["y"].to_numpy()))
    return float(step[step < 100].sum()) / 1000.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    nc = cfg["notice"]
    W, min_g = float(nc["max_lookback_s"]), float(nc["min_guard_s"])
    req = cfg["requirement"]
    rng = np.random.default_rng(int(cfg["project"]["seed"]))

    samples = pd.read_parquet(P["samples"]).reset_index(drop=True)
    events = pd.read_parquet(P["events"])
    ev = events[events["split"] == "test"]
    used_all = False
    if ev.empty:
        ev, used_all = events, True
        print("ATTENTION : aucune dégradation de test ; tous les passages sont utilisés (optimiste)")
    if ev.empty:
        raise SystemExit("aucune dégradation dans les traces : vérifiez requirement.rtt_ms / ul_mbps")
    n = len(ev)

    bench = pd.read_csv(P["bench_summary"]) if P["bench_summary"].exists() else None
    sbi = pd.read_csv(P["sbi_pairs"]) if P["sbi_pairs"].exists() else None
    dm = DelayModel(cfg, bench, sbi, rng)

    rows = []

    def add(source, param, values, prov):
        for (_, e), v in zip(ev.iterrows(), values):
            rows.append({"event_id": int(e["event_id"]), "run_id": int(e["run_id"]), "seg_id": int(e["seg_id"]),
                         "cluster": int(e["cluster"]), "source": source, "param": float(param),
                         "notice_s": float(v), "provenance": prov})

    # --- réactive ---------------------------------------------------------
    nat = dm.native("reactive_native")
    if nat is not None:
        add("reactive", 1.0, -rng.choice(nat, n) / 1000.0, "banc natif (QoS non garantie)")
    else:
        nat_q = dm.native("qosmon_native")
        if nat_q is not None:
            add("reactive", 1.0, -rng.choice(nat_q, n) / 1000.0, "banc natif (surveillance QoS)")
        else:
            d = dm.detect(1.0, n) + dm.chain("reactive", n)
            prov = "fallback" if dm.uses_fallback() else "banc émulé + SBI"
            add("reactive", 1.0, -d, prov)

    # --- seuil de garde -------------------------------------------------------
    by_run = {rid: g for rid, g in samples.groupby("run_id")}
    test_runs = ev["run_id"].unique()
    km = sum(path_km(by_run[r]) for r in test_runs if r in by_run)
    fa_rows = []
    prev_end = {}
    for _, g_ in events.sort_values("t_d").groupby("run_id"):
        p_ = -np.inf
        for eid_, te_ in zip(g_["event_id"], g_["t_end"]):
            prev_end[int(eid_)] = p_
            p_ = max(p_, float(te_))
    for g_frac in nc["guard_fractions"]:
        g_frac = float(g_frac)
        lead = np.zeros(n)
        for i, (_, e) in enumerate(ev.iterrows()):
            s = by_run[int(e["run_id"])]
            cond = tr.guard_condition(s, req, g_frac)
            lead[i] = e["t_d"] - guard_onset(s["t"].to_numpy(), cond, float(e["t_d"]), W,
                                             prev_end.get(int(e["event_id"]), -np.inf))
        dm.provenance.clear()
        delay = dm.detect(g_frac, n) + dm.chain(nc["guard_chain"], n)
        prov = "fallback" if dm.uses_fallback() else "traces + banc émulé + SBI"
        add("guard", g_frac, lead - delay, prov)
        n_fa = 0
        for r in test_runs:
            s = by_run.get(int(r))
            if s is None:
                continue
            t = s["t"].to_numpy()
            edges = rising_edges(t, tr.guard_condition(s, req, g_frac), min_g)
            evr = events[events["run_id"] == r]
            wins = [(float(d_) - W, float(e_)) for d_, e_ in zip(evr["t_d"], evr["t_end"])]
            n_fa += sum(1 for te in edges if not any(w0 <= te <= w1 for w0, w1 in wins))
        fa_rows.append({"source": "guard", "param": g_frac, "n_false": n_fa, "km": km,
                        "per_km": n_fa / km if km > 0 else np.nan})

    # --- prédictive -----------------------------------------------------------
    if P["pred_alarms"].exists():
        al = pd.read_csv(P["pred_alarms"])
        fa_p = pd.read_csv(P["pred_fa"])
        for theta in sorted(al["theta"].unique()):
            theta = float(theta)
            sub = al[np.isclose(al["theta"], theta)].set_index("event_id")["notice_raw_s"]
            raw = ev["event_id"].map(sub).to_numpy(float)
            dm.provenance.clear()
            chain = dm.chain("predictive", n)
            prov = "fallback" if dm.uses_fallback() else "prédicteur + SBI"
            add("predictive", theta, np.where(np.isfinite(raw), raw - chain, NEG), prov)
            row = fa_p[np.isclose(fa_p["theta"], theta)]
            fa_rows.append({"source": "predictive", "param": theta,
                            "n_false": int(row["n_false"].iloc[0]) if len(row) else 0,
                            "km": float(row["km"].iloc[0]) if len(row) else km,
                            "per_km": float(row["per_km"].iloc[0]) if len(row) else np.nan})
    else:
        print("ATTENTION : pas de prédicteur (lancez 22_train_predictor.py) ; source prédictive absente")

    out = pd.DataFrame(rows)
    out.to_parquet(ensure_parent(P["notice"]), index=False)
    pd.DataFrame(fa_rows).to_csv(P["notice_fa"], index=False)
    write_json(P["notice_meta"], {"n_events": n, "used_all_runs": used_all, "test_km": km})

    print(f"{n} dégradations, {len(out)} échantillons de préavis -> {P['notice']}")
    summ = out.replace(NEG, np.nan).groupby(["source", "param", "provenance"])["notice_s"].agg(
        median="median", p05=lambda x: x.quantile(0.05), no_warning=lambda x: x.isna().mean())
    print(summ.to_string())
    if (out["provenance"] == "fallback").any():
        print("\nATTENTION : certaines sources utilisent les délais de secours (fallback). "
              "Mesurez-les sur le banc avant toute conclusion.")


if __name__ == "__main__":
    main()
