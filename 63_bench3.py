#!/usr/bin/env python3
"""Étape 63 : benchmark à 3 scénarios dans SUMO, même conduite pour les trois (pleine vitesse,
ralentir à l'alerte) : seule l'information reçue du réseau change.

  1. Sans NEF          S0_aucune_alerte   aucune alerte
  2. NEF standard      B0_full            alerte réactive (Monitoring Event)
  3. NEF + IA          B5_nef_ia          alerte réactive + NWDAF (modèle choisi par 22)
                       (B5g_nef_ia_garde avec --avec-moniteur : + moniteur QoS, seuil de garde)

Les deux réglages de la boucle SUMO sont à choisir explicitement :
  --rewarn on|off        ré-avertir la navette à chaque passage dans une dégradation qui dure
  --brake-margin M       finir de freiner M m (+ un pas de temps) avant le segment ; « none » = ancienne courbe

Exemple :
  python 63_bench3.py --config config/berlin.yaml --rewarn on --brake-margin 1 --seeds 1 2 3 4 5
Sorties : results/.../bench3_<réglages>/*.json, tables/bench3_<réglages>.csv, figures/fig_bench3_<réglages>.png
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

from herald.config import ROOT, ensure_parent, load_config, paths  # noqa: E402

COLORS = {"S0_aucune_alerte": "#9E9E9E", "B0_full": "#537992", "B5_nef_ia": "#00AEC8", "B5g_nef_ia_garde": "#00AEC8", "B6_herald_ia": "#572A4B"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--rewarn", choices=["on", "off"], required=True)
    ap.add_argument("--brake-margin", required=True, help="marge en m (ex. 1) ou « none » pour l'ancienne courbe")
    ap.add_argument("--avec-moniteur", action="store_true", help="scénario 3 = NEF + moniteur QoS + NWDAF")
    ap.add_argument("--notice", choices=["offline", "bench"], help="préavis hors ligne (défaut) ou mesurés sur le banc")
    ap.add_argument("--schedule", choices=["model", "passes"], help="calendrier modèle (défaut) ou vrais passages")
    ap.add_argument("--operator", help="avec --schedule passes : op1 ou op2 (défaut : alterné selon la graine)")
    ap.add_argument("--avec-herald", action="store_true",
                    help="ajoute le scénario 4 : NEF + IA + loi de vitesse HERALD (B6_herald_ia)")
    ap.add_argument("--rho", type=float, help="budget de risque de la loi HERALD (ρ de fonctionnement choisi par 62)")
    ap.add_argument("--seeds", type=int, nargs="*")
    ap.add_argument("--jobs", type=int)
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    ia = "B5g_nef_ia_garde" if a.avec_moniteur else "B5_nef_ia"
    if ia not in cfg["policies"]:
        sys.exit(f"politique {ia} absente de la config : appliquez d'abord le correctif (config/herald.yaml)")
    labels = {"S0_aucune_alerte": "1. No NEF",
              "B0_full": "2. Standard NEF (reactive alert)",
              ia: "3. NEF + AI (NWDAF)" + (" + QoS monitor" if a.avec_moniteur else "")}
    if a.avec_herald:
        labels["B6_herald_ia"] = "4. NEF + AI + HERALD speed law"
    bm = None if a.brake_margin.lower() == "none" else float(a.brake_margin)
    tag = (f"rw{a.rewarn}_bm{'none' if bm is None else f'{bm:g}'}" + ("_mon" if a.avec_moniteur else "")
           + ("_nbench" if a.notice == "bench" else "") + (f"_sp{a.operator or ''}" if a.schedule == "passes" else ""))
    EXTRA = ((["--notice", a.notice] if a.notice else []) + (["--schedule", a.schedule] if a.schedule else [])
             + (["--operator", a.operator] if a.operator else []))
    seeds = a.seeds or cfg["benchmark"]["seeds"]
    tag += ("_herald" if a.avec_herald else "") + (f"_rho{a.rho:g}" if a.rho is not None else "")
    EXTRA += ["--rho", str(a.rho)] if a.rho is not None else []
    out_dir = Path(P["results"]) / f"bench3_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*.json"):
        f.unlink()
    print(f"réglages : ré-avertissement {a.rewarn}, marge de freinage {'ancienne courbe' if bm is None else f'{bm:g} m'}")
    print(f"{len(labels)} scénarios × {len(seeds)} graines = {len(labels) * len(seeds)} simulations (sans fenêtre SUMO)")

    def run(job):
        pol, s = job
        cmd = [sys.executable, str(ROOT / "41_run_closed_loop.py"), "--policy", pol, "--seed", str(s),
               "--rewarn", a.rewarn, "--out", f"../bench3_{tag}/{pol}_s{s}.json"]
        if bm is not None:
            cmd += ["--brake-margin", str(bm)]
        if a.config:
            cmd += ["--config", a.config]
        cmd += EXTRA
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
        tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
        return pol, s, r.returncode, tail[0]

    jobs = [(p, s) for p in labels for s in seeds]
    fails = 0
    with ThreadPoolExecutor(max_workers=int(a.jobs or cfg["sweep"]["jobs"])) as ex:
        for i, (pol, s, code, tail) in enumerate(ex.map(run, jobs), 1):
            fails += code != 0
            print(f"[{i}/{len(jobs)}] {'ok' if code == 0 else 'ÉCHEC'} {labels[pol]} graine {s} {'' if code == 0 else tail}",
                  flush=True)

    rows = [json.load(open(f, encoding="utf-8")) for f in sorted(out_dir.glob("*.json"))]
    if not rows:
        sys.exit("aucune simulation réussie : relancez une commande 41 à la main pour voir l'erreur")
    df = pd.DataFrame(rows)
    agg = (df.groupby("policy")
           .agg(graines=("seed", "size"),
                trop_vite_pct=("exposure", lambda x: 100 * x.mean()), trop_vite_sd=("exposure", lambda x: 100 * x.std()),
                passages_avertis_pct=("warned_share", lambda x: 100 * x.mean()),
                passages_repetes_pct=("repeat_share", lambda x: 100 * x.mean()),
                trop_vite_100km=("unsafe_per_100km", "mean"),
                arret_urgence_s=("mrm_time_s", "mean"),
                tour_s=("mean_lap_s", "mean"), tour_sd=("mean_lap_s", "std"),
                ralent_inutiles_km=("false_slowdowns_per_km", "mean"))
           .reindex([p for p in labels if p in set(df["policy"])]).reset_index())
    agg.insert(1, "scenario", agg["policy"].map(labels))
    tab = ensure_parent(Path(P["tables_dir"]) / f"bench3_{tag}.csv")
    agg.to_csv(tab, index=False)
    with pd.option_context("display.max_columns", 20, "display.width", 220):
        print("\nBenchmark 3 scénarios (moyenne sur les graines) :")
        print(agg.drop(columns=["policy"]).to_string(index=False, float_format=lambda v: f"{v:.1f}"))

    fig, axs = plt.subplots(1, 3, figsize=(12, 3.6))
    y = np.arange(len(agg))
    c = [COLORS.get(p, "#00AEC8") for p in agg["policy"]]
    axs[0].barh(y, agg["trop_vite_pct"], xerr=agg["trop_vite_sd"].fillna(0), color=c)
    axs[0].set_xlabel("degradations entered too fast (%)")
    axs[1].barh(y, agg["passages_avertis_pct"], color=c)
    axs[1].set_xlabel("passes warned before entry (%)")
    axs[2].barh(y, agg["tour_s"], xerr=agg["tour_sd"].fillna(0), color=c)
    axs[2].set_xlabel("mean lap time (s)")
    axs[0].set_yticks(y, agg["scenario"], fontsize=8)
    for ax in axs[1:]:
        ax.set_yticks(y, [""] * len(y))
    for ax in axs:
        ax.invert_yaxis()
        ax.grid(axis="x", alpha=0.3)
    fig.suptitle(f"Three scenarios, same degradations and same seeds ({tag})", fontsize=9)
    fig.tight_layout()
    fd = Path(P["fig_dir"])
    fd.mkdir(parents=True, exist_ok=True)
    fig.savefig(fd / f"fig_bench3_{tag}.png", dpi=150)
    plt.close(fig)

    # préavis réellement mesuré sur free5GC pour les mêmes 3 scénarios, si le banc a rejoué les traces
    bb = Path(P["tables_dir"]) / "bench_replay_notice.csv"   # écrit par 14 au dernier rejeu (définition alignée)
    if bb.exists():
        print(f"\nSur le banc free5GC, dernier rejeu des traces (préavis mesuré, s ; {bb.name}) :")
        print(pd.read_csv(bb).to_string(index=False))
    print(f"\ntableau : {tab}\nfigure : {fd / f'fig_bench3_{tag}.png'}\n{fails} échec(s)")


if __name__ == "__main__":
    main()
