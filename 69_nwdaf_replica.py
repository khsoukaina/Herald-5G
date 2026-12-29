#!/usr/bin/env python3
"""Étape 69 : pourquoi le NWDAF du banc alerte-t-il plus tard que le calcul hors ligne ?

Pour chaque passage rejoué sur le banc, trois séries d'alertes, toutes en temps de la TRACE (aucune horloge en jeu) :
  hors ligne : variables calculées sur tout le passage d'un coup (comme 22 et 30) ;
  réplique   : même calcul que le NWDAF, ligne par ligne, avec sa mémoire de nwdaf.history_s secondes ;
  banc       : alertes réellement émises par le NWDAF pendant le rejeu (nwdaf_alarms.jsonl, champ t_trace).

Lecture :
  réplique ≈ banc, mais ≠ hors ligne  -> la mémoire du NWDAF (history_s) change les variables : l'allonger ;
  réplique ≠ banc                     -> le NWDAF ne reçoit pas les mêmes données que la trace (à creuser) ;
  les trois ≈                         -> l'écart vient de la façon d'attribuer les alertes aux dégradations.

  python 69_nwdaf_replica.py --config config/berlin.yaml
"""
import argparse
import json
import pickle
import sys
from collections import deque

import numpy as np
import pandas as pd

from herald.config import load_config, paths
from herald.predictor import alarm_starts, make_features, operating_theta


def match(a, b, tol):
    """Part des alertes de a qui ont une alerte de b à ±tol s."""
    if len(a) == 0:
        return np.nan
    b = np.sort(np.asarray(b, float))
    if len(b) == 0:
        return 0.0
    k = np.clip(np.searchsorted(b, a), 1, len(b) - 1) if len(b) > 1 else np.zeros(len(a), int)
    d = np.minimum(np.abs(b[k] - a), np.abs(b[np.maximum(k - 1, 0)] - a))
    return float((d <= tol).mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--history", type=float, help="mémoire de la réplique en s (défaut : nwdaf.history_s)")
    ap.add_argument("--tol", type=float, default=1.5, help="tolérance d'appariement des alertes (s)")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    with open(P["pred_model"], "rb") as f:
        M = pickle.load(f)
    th = operating_theta(cfg["nwdaf"]["theta"], P)
    refr = float(cfg["predictor"]["refractory_s"])
    hist = float(a.history if a.history is not None else cfg["nwdaf"]["history_s"])
    smp = pd.read_parquet(P["samples"])
    runs = pd.read_csv(P["replay_runs"])
    nw = pd.DataFrame([json.loads(l) for l in open(P["nwdaf_log"], encoding="utf-8") if l.strip()]) \
        if P["nwdaf_log"].exists() else pd.DataFrame()
    if runs.empty:
        sys.exit("aucun rejeu dans replay_runs.csv")
    print(f"θ = {th:g}, période réfractaire {refr:g} s, mémoire de la réplique {hist:g} s")
    tot = []
    for _, r in runs.drop_duplicates("run_id", keep="last").iterrows():
        rid, lo, hi = int(r["run_id"]), int(r["t_start_ns"]), int(r["t_end_ns"])
        g = smp[smp["run_id"] == rid].sort_values("t").reset_index(drop=True)
        if g.empty:
            continue
        t = g["t"].to_numpy(float)
        # hors ligne
        Xb = make_features(g).reindex(columns=M["columns"])
        sb = M["model"].predict_proba(Xb)[:, 1]
        ab = alarm_starts(t, sb, th, refr)
        # réplique du NWDAF
        cols = ["run_id", "t", "s", "rtt_ms", "ul_mbps"] + [c for c in g.columns if c.startswith("f_")]
        buf, so = deque(), np.empty(len(g))
        for i, row in enumerate(g[cols].to_dict("records")):
            buf.append(row)
            while buf and row["t"] - buf[0]["t"] > hist:
                buf.popleft()
            X = make_features(pd.DataFrame(list(buf))).reindex(columns=M["columns"])
            so[i] = M["model"].predict_proba(X.iloc[[-1]])[:, 1][0]
        ao = alarm_starts(t, so, th, refr)
        # banc
        if not nw.empty and "t_trace" in nw:
            sel = nw[(nw["run_id"].astype(float) == float(rid)) & (nw["t_alarm_ns"] >= lo) & (nw["t_alarm_ns"] <= hi)]
            abench = np.sort(sel["t_trace"].astype(float).to_numpy())
        else:
            abench = np.array([])
        dt = np.diff(t)
        row = {"run_id": rid, "lignes": len(g), "pas_median_s": float(np.median(dt)) if len(dt) else np.nan,
               "ecart_score_moyen": float(np.nanmean(np.abs(sb - so))),
               "alertes_hors_ligne": len(ab), "alertes_replique": len(ao), "alertes_banc": len(abench),
               "replique_vs_hors_ligne": match(ao, ab, a.tol), "banc_vs_replique": match(abench, ao, a.tol),
               "banc_vs_hors_ligne": match(abench, ab, a.tol)}
        tot.append(row)
    d = pd.DataFrame(tot)
    with pd.option_context("display.width", 200, "display.max_columns", 20):
        print(d.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    if len(d):
        print(f"\nmoyennes : écart de score {d['ecart_score_moyen'].mean():.3f} ; "
              f"réplique↔hors ligne {d['replique_vs_hors_ligne'].mean():.0%} ; "
              f"banc↔réplique {d['banc_vs_replique'].mean():.0%} ; banc↔hors ligne {d['banc_vs_hors_ligne'].mean():.0%} "
              f"(part des alertes appariées à ±{a.tol:g} s)")


if __name__ == "__main__":
    main()
