#!/usr/bin/env python3
"""Étape 40 : construit la ligne de navettes dans SUMO (boucle de même longueur que la ligne des traces)."""
import argparse

import pandas as pd

from herald.config import load_config, paths, write_json
from herald.sumo_util import build_loop_net


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    seg = pd.read_csv(P["segments"])
    L_trace = float(seg["s_end"].max())
    info = build_loop_net(P["sumo_dir"], L_trace)
    info["trace_length_m"] = L_trace
    info["scale"] = info["lap_length_m"] / L_trace
    write_json(P["line_info"], info)
    print(f"réseau SUMO : {info['net']}  (tour {info['lap_length_m']:.0f} m, ligne des traces {L_trace:.0f} m, "
          f"échelle {info['scale']:.3f})")
    print("pour le voir : sumo-gui -n " + info["net"])


if __name__ == "__main__":
    main()
