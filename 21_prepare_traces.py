#!/usr/bin/env python3
"""Étape 21 : prépare les traces radio (DoNext, Berlin V2X ou autre) pour HERALD.

Sorties : échantillons projetés sur la ligne, dégradations, passages par segment, table des segments
(probabilité de dégradation, statistiques, groupe), persistance des dégradations entre passages.
"""
import argparse

import numpy as np


from herald.config import ensure_parent, load_config, paths, write_json
from herald import traces as tr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    tc = cfg["traces"]
    req = cfg["requirement"]

    df = tr.load_raw(tc)
    df = tr.assign_runs(df, float(tc["run_gap_s"]))
    df = tr.resample(df, tc.get("resample_hz"))
    df, lat0, lon0 = tr.add_xy(df)
    lengths = tr.run_lengths(df)
    ref_run = int(lengths.idxmax()) if str(tc.get("reference_run", "auto")) == "auto" else int(tc["reference_run"])
    ref = tr.build_reference(df, ref_run)
    L = ref[3]
    df = tr.project(df, ref, float(tc["max_offroute_m"]))
    df = df.sort_values(["run_id", "t"]).reset_index(drop=True)
    print(f"{df['run_id'].nunique()} passages, ligne de référence = passage {ref_run} ({L:.0f} m)")

    df["bad"] = tr.flag_bad(df, req)
    events, in_ev = tr.detect_events(df, float(req["min_bad_s"]))
    if events.empty:
        raise SystemExit("aucune dégradation détectée : vérifiez requirement.rtt_ms / ul_mbps et le nom des colonnes")
    df["in_event"] = in_ev
    seg_m = float(tc["segment_m"])
    df = tr.add_visits(df, seg_m)
    visits = tr.visit_table(df)
    seg = tr.segment_table(df, visits, L, seg_m)
    seg["cluster"] = tr.cluster_segments(seg, int(tc["clusters"]), int(cfg["project"]["seed"]))
    split = tr.split_runs(df, float(tc["test_fraction"]))
    df["split"] = df["run_id"].map(split)
    events["seg_id"] = np.floor(events["s_d"] / seg_m).astype(int).clip(upper=len(seg) - 1)
    events["split"] = events["run_id"].map(split)
    events = events.merge(seg[["seg_id", "cluster"]], on="seg_id", how="left")
    pers = tr.persistence(visits, float(tc["persistence_min_gap_s"]), float(tc["persistence_fallback_s"]))

    runs = df.groupby("run_id").agg(t_start=("t", "min"), t_end=("t", "max"), n=("t", "size"))
    runs["length_m"] = lengths.reindex(runs.index)
    runs["split"] = runs.index.map(split)

    df.to_parquet(ensure_parent(P["samples"]), index=False)
    events.to_parquet(P["events"], index=False)
    visits.to_parquet(P["visits"], index=False)
    seg.to_csv(P["segments"], index=False)
    runs.to_csv(P["runs"])
    write_json(P["persistence"], {**pers, "lap_length_m": L, "lat0": lat0, "lon0": lon0, "reference_run": ref_run})

    n_test = int((events["split"] == "test").sum())
    print(f"{len(events)} dégradations (dont {n_test} dans les passages de test), {len(seg)} segments de {seg_m:.0f} m")
    print(f"probabilité de dégradation par passage : moyenne {seg['p_deg'].mean():.3f}, max {seg['p_deg'].max():.3f}")
    print(f"persistance : T_c = {pers['T_c_s']:.0f} s sur {pers['n_pairs']} paires "
          f"({'fiable' if pers['reliable'] else 'NON fiable : valeur de secours'})")
    if n_test == 0:
        print("ATTENTION : aucune dégradation dans les passages de test ; ajoutez des données ou baissez l'exigence")


if __name__ == "__main__":
    main()
