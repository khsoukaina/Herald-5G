#!/usr/bin/env python3
"""24 : diagnostic des passages Berlin V2X, avant de lancer la chaîne. Ne modifie rien.

Pour chaque type de tour (délai, débit montant, débit descendant) : combien de passages existent, combien couvrent
le tour complet, et combien couvrent le tronçon choisi par 23 (berlin_summary.json). Montre aussi la part de
dégradations par tronçon de 3 km, pour le RTT (≥ seuil) et pour le débit montant (≤ 8 / 16 Mbit/s).

   python 24_berlin_passes.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from herald.config import load_config  # noqa: E402

RAW = ROOT / "data" / "berlin" / "raw"


def main():
    thr = float(load_config(str(ROOT / "config" / "herald.yaml"))["requirement"]["rtt_ms"])
    df = pd.read_parquet(RAW / "cellular_dataframe.parquet")
    if isinstance(df.index, pd.DatetimeIndex) or df.index.name:
        df = df.reset_index()
    t = pd.to_datetime(df["timestamp"], utc=True)
    d = pd.DataFrame({"t": (t - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds(), "pos": df["Pos in Ref Round"],
                      "op": "op" + df["operator"].astype(str), "dev": df["device"].astype(str), "meas": df["measurement"],
                      "type": df["measured_qos"].astype(str) + "-" + df["direction"].astype(str),
                      "ping": df["ping_ms"], "rate": df["datarate"] / 1e6})
    print(f"lignes sans position sur le tour (Pos in Ref Round vide) : {d['pos'].isna().mean():.1%}")
    d = d.dropna(subset=["t", "pos"])
    d["tb"] = np.floor(d["t"])
    d = d.groupby(["op", "dev", "meas", "type", "tb"], as_index=False)[["pos", "ping", "rate"]].mean()
    d = d.sort_values(["op", "dev", "meas", "tb"])
    key = d["op"] + d["dev"] + d["meas"].astype(str) + d["type"]
    new = (key != key.shift()) | (d["tb"].diff() > 120) | (d["pos"].diff() < -5000)
    d["run"] = new.cumsum()
    L = float(d["pos"].max())
    sj = RAW / "berlin_summary.json"
    lo, hi = json.loads(sj.read_text())["window_km"] if sj.exists() else (0.0, L / 1000)
    lo, hi = 1000 * lo, 1000 * hi
    g = d.groupby("run").agg(op=("op", "first"), type=("type", "first"), pmin=("pos", "min"), pmax=("pos", "max"),
                             n=("pos", "size"), dur=("tb", lambda x: x.max() - x.min()))
    g["cover_tour"] = (g["pmax"] - g["pmin"]) / L
    w = d[(d["pos"] >= lo) & (d["pos"] < hi)].groupby("run")["pos"].agg(lambda x: (x.max() - x.min()) / max(hi - lo, 1))
    g["cover_troncon"] = w.reindex(g.index).fillna(0.0)
    print(f"\ntour de référence {L / 1000:.1f} km ; tronçon de 23 : {lo / 1000:.1f} -> {hi / 1000:.1f} km\n")
    tab = g.groupby(["op", "type"]).agg(passages=("n", "size"), tour_complet_80=("cover_tour", lambda x: int((x >= .8).sum())),
                                        troncon_80=("cover_troncon", lambda x: int((x >= .8).sum())),
                                        troncon_60=("cover_troncon", lambda x: int((x >= .6).sum())),
                                        duree_med_min=("dur", lambda x: round(x.median() / 60, 1)))
    print(tab.to_string())

    print("\n== part de dégradations par tronçon de 3 km (tous opérateurs)")
    d["km3"] = (d["pos"] // 3000 * 3).astype(int)
    rows = []
    for k, x in d.groupby("km3"):
        de = x[x["type"].str.startswith("delay")]["ping"].dropna()
        up = x[x["type"] == "datarate-uplink"]["rate"].dropna()
        rows.append({"tronçon_km": f"{k}-{k + 3}", f"RTT≥{thr:g}ms": f"{(de >= thr).mean():.1%}" if len(de) else "—",
                     "montant≤8": f"{(up <= 8).mean():.1%}" if len(up) else "—",
                     "montant≤16": f"{(up <= 16).mean():.1%}" if len(up) else "—"})
    print(pd.DataFrame(rows).to_string(index=False))


if __name__ == "__main__":
    main()
