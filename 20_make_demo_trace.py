#!/usr/bin/env python3
"""Étape 20 (démo seulement) : génère une trace SYNTHÉTIQUE pour tester toute la chaîne sans banc ni données.

Boucle de ~2,4 km, passages répétés, trous de couverture fixes, dégradations passagères qui durent
plusieurs passages, montées progressives du RTT (pour le seuil de garde) et pics brefs.
Ces données ne mesurent rien : ne jamais en tirer un résultat.
"""
import argparse
import math

import numpy as np
import pandas as pd

from herald.config import ensure_parent, resolve

LAT0, LON0 = 49.50, 5.98
R = 380.0  # m, rayon de la boucle


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/demo/raw/demo_trace.csv")
    ap.add_argument("--runs", type=int, default=60)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    L = 2 * math.pi * R
    speed = 6.0
    lap_s = L / speed
    period = 600.0  # un passage toutes les 10 minutes

    fixed = [(0.18 * L, 60.0, 260.0), (0.62 * L, 40.0, 180.0)]  # (centre, demi-largeur, RTT max)
    horizon = a.runs * period
    transient = []
    for _ in range(14):
        transient.append({"s": rng.uniform(0, L), "w": rng.uniform(25, 60), "t0": rng.uniform(0, horizon),
                          "life": rng.exponential(1500.0), "peak": rng.uniform(150, 400)})

    rows = []
    for r in range(a.runs):
        t_start = r * period + rng.uniform(0, 30)
        n = int(lap_s)
        for i in range(n):
            t = t_start + i
            s = (i * speed) % L
            ang = s / R
            lat = LAT0 + math.degrees(R * math.sin(ang) / 6371000.0)
            lon = LON0 + math.degrees(R * math.cos(ang) / (6371000.0 * math.cos(math.radians(LAT0))))
            rtt = 30.0 * rng.lognormal(0, 0.15)
            for c, w, peak in fixed:
                d = abs((s - c + L / 2) % L - L / 2)
                if d < w + 40:  # montée progressive sur 40 m
                    rtt += peak * max(0.0, min(1.0, (w + 40 - d) / 40.0))
            for h in transient:
                if h["t0"] <= t <= h["t0"] + h["life"]:
                    d = abs((s - h["s"] + L / 2) % L - L / 2)
                    if d < h["w"] + 30:
                        rtt += h["peak"] * max(0.0, min(1.0, (h["w"] + 30 - d) / 30.0))
            if rng.random() < 0.004:  # pic bref, sans montée
                rtt += rng.uniform(120, 300)
            ul = max(0.2, 25.0 * math.exp(-max(0.0, rtt - 40) / 120.0) * rng.lognormal(0, 0.1))
            rsrp = -80 - 0.08 * max(0.0, rtt - 30) + rng.normal(0, 2)
            sinr = 18 - 0.05 * max(0.0, rtt - 30) + rng.normal(0, 1.5)
            rows.append((r, t, lat + rng.normal(0, 2e-5), lon + rng.normal(0, 2e-5), rtt, ul, rsrp, sinr))
    df = pd.DataFrame(rows, columns=["run_id", "t", "lat", "lon", "rtt_ms", "ul_mbps", "rsrp", "sinr"])
    out = ensure_parent(resolve(a.out))
    df.to_csv(out, index=False)
    print(f"trace SYNTHÉTIQUE : {len(df)} échantillons, {a.runs} passages -> {out}")


if __name__ == "__main__":
    main()
