#!/usr/bin/env python3
"""Étape 41 : une simulation en boucle fermée (SUMO + TraCI) pour une politique.

Les navettes tournent sur la ligne ; chaque segment se dégrade selon sa probabilité mesurée dans les
traces et la persistance T_c ; les sources d'alerte de la politique avertissent avec des préavis tirés
des échantillons de 30 ; HERALD fixe la vitesse de chaque navette en direct via TraCI.

Exemples :
  python 41_run_closed_loop.py --policy B4_herald_fleet
  python 41_run_closed_loop.py --policy B4_herald_fleet --gui                (voir dans sumo-gui)
  python 41_run_closed_loop.py --policy B4_herald_fleet --breach-at 3000 --breach-delta 2
"""
import argparse
import json
import time

import numpy as np
import pandas as pd

from herald.config import ensure_parent, load_config, paths, read_json, write_json
from herald.sim import LineSim, samples_by_source, start_traci
from herald.speed import NEG, build_speed_table, policy_sources
from herald.sumo_util import ensure_sumo_home, write_run_files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--rho", type=float)
    ap.add_argument("--headway", type=float)
    ap.add_argument("--latency-ref", type=float, help="pour B2 : latence de référence (s)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--laps", type=int)
    ap.add_argument("--shuttles", type=int)
    ap.add_argument("--breach-at", type=float, help="instant (s) où la chaîne de notification ralentit")
    ap.add_argument("--breach-delta", type=float, default=0.0, help="retard ajouté à la chaîne (s)")
    ap.add_argument("--monitor", choices=["on", "off"], help="force le moniteur (défaut : selon la politique)")
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--rewarn", choices=["on", "off"],
                    help="ré-avertir à chaque passage (défaut : sim.rewarn_each_pass de la config)")
    ap.add_argument("--traj", help="dossier où écrire trajectory.csv, episodes.csv et unsafe_events.csv")
    ap.add_argument("--brake-margin", type=float,
                    help="marge de freinage en m (défaut : sim.brake_margin_m ; absent = ancienne courbe)")
    ap.add_argument("--notice", choices=["offline", "bench"],
                    help="préavis : offline = calculés hors ligne (30) ; bench = mesurés sur le banc (14)")
    ap.add_argument("--schedule", choices=["model", "passes"],
                    help="dégradations : model = p_deg et T_c ; passes = états observés aux vrais passages")
    ap.add_argument("--operator", help="avec --schedule passes : texte du nom de fichier (ex. op1)")
    ap.add_argument("--out", help="fichier JSON de résultat")
    a = ap.parse_args()

    cfg = load_config(a.config)
    P = paths(cfg)
    ensure_sumo_home()
    pol = cfg["policies"][a.policy]
    notice_src = a.notice or cfg["sim"].get("notice_source", "offline")
    sched_mode = a.schedule or cfg["sim"].get("schedule", "model")
    headway = float(a.headway if a.headway is not None else cfg["sim"]["headway_s"])
    laps = int(a.laps or cfg["sim"]["laps"])
    n_sh = int(a.shuttles or cfg["sim"]["n_shuttles"])
    rho = float(a.rho if a.rho is not None else cfg["herald"]["default_rho"])

    seg = pd.read_csv(P["segments"])
    notice = pd.read_parquet(P["notice"])
    pers = read_json(P["persistence"])
    T_c = float(pers["T_c_s"])
    info = read_json(P["line_info"])
    fa = pd.read_csv(P["notice_fa"]) if P["notice_fa"].exists() else pd.DataFrame(columns=["source", "param", "per_km"])

    table = build_speed_table(cfg, a.policy, seg, notice, T_c, rho=rho, headway_s=headway,
                              latency_ref_s=a.latency_ref, seed=a.seed)
    scale = float(info["scale"])
    seg_sumo = seg.copy()
    seg_sumo["s_start"] = seg_sumo["s_start"] * scale
    seg_sumo["length"] = seg_sumo["length"] * scale

    keys = [k for k in policy_sources(cfg, pol) if k != "fleet"]
    fa_rates = {}
    for _, r in fa.iterrows():
        k = f"{r['source']}@{float(r['param']):g}"
        fa_rates[k] = float(r["per_km"]) if pd.notna(r["per_km"]) else 0.0
    notice_sim = notice            # la table de vitesse (promesse) reste calculée sur les préavis hors ligne
    if notice_src == "bench":
        from herald.trace_inputs import bench_fa, bench_notice
        notice_sim = bench_notice(P, NEG)
        fa_rates.update(bench_fa(P))
        print(f"préavis mesurés sur le banc : {notice_sim['event_id'].nunique()} dégradations rejouées", flush=True)
    samples = samples_by_source(notice_sim, keys)
    reactive = samples_by_source(notice_sim, ["reactive"])["reactive"]["__all__"]
    reactive_delays = -reactive[reactive > NEG / 2]

    run_name = (f"{a.policy}_rho{rho:g}_h{headway:g}_s{a.seed}"
                + (f"_lat{a.latency_ref:g}" if a.latency_ref is not None else "")
                + (f"_breach{a.breach_delta:g}" if a.breach_at is not None else "")
                + (f"_mon{a.monitor}" if a.monitor else "")
                + (f"_rw{a.rewarn}" if a.rewarn else "")
                + (f"_bm{a.brake_margin:g}" if a.brake_margin is not None else "")
                + (f"_n{notice_src}" if notice_src != "offline" else "")
                + (f"_sch{sched_mode}{a.operator or ''}" if sched_mode != "model" else ""))
    if a.brake_margin is not None:
        cfg["sim"]["brake_margin_m"] = a.brake_margin
    run_dir = P["sumo_dir"] / "runs" / run_name
    cfg_file = write_run_files(run_dir, info, cfg, n_sh, headway, laps, float(cfg["sim"]["step_s"]))

    rng = np.random.default_rng(a.seed)
    sim = LineSim(cfg, a.policy, table, seg_sumo, samples, fa_rates, T_c, info, rng,
                  breach_at=a.breach_at, breach_delta=a.breach_delta,
                  monitor=None if a.monitor is None else a.monitor == "on",
                  reactive_delays=reactive_delays,
                  rewarn=None if a.rewarn is None else a.rewarn == "on", gui=a.gui, log_traj=bool(a.traj))
    sched_info = None
    if sched_mode == "passes":
        from herald.trace_inputs import pass_schedule
        sim.sched, sched_info = pass_schedule(P, sim.J, float(cfg["sim"]["max_time_s"]) + 10.0, a.seed, a.operator,
                                              float(cfg["sim"].get("pass_gap_cap_s", 3600)), cfg=cfg)
        print(f"calendrier des vrais passages : {sched_info}", flush=True)
    T = start_traci(cfg, cfg_file, a.seed, a.gui)
    t0 = time.time()
    try:
        sim.run(T, float(cfg["sim"]["max_time_s"]))
    finally:
        T.close()
    res = sim.results()
    res.update({"policy": a.policy, "rho": rho, "headway_s": headway, "seed": a.seed, "laps": laps,
                "n_shuttles": n_sh, "latency_ref_s": a.latency_ref, "breach_delta_s": a.breach_delta,
                "monitor": a.monitor, "T_c_s": T_c, "T_c_reliable": pers.get("reliable"),
                "wall_time_s": time.time() - t0,
                "planned_v_cap_mean": float(table["v_cap"].mean()),
                "notice_source": notice_src, "schedule": sched_mode, "schedule_info": sched_info})
    out = ensure_parent(P["cl_dir"] / f"{run_name}.json") if not a.out else ensure_parent(P["cl_dir"] / a.out)
    write_json(out, res)
    pd.DataFrame(sim.unsafe_log).to_csv(run_dir / "unsafe_events.csv", index=False)
    if a.traj:
        from pathlib import Path
        td = Path(a.traj)
        td.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(sim.traj, columns=["t", "vid", "s_m", "v", "mode", "seg"]).to_csv(td / "trajectory.csv", index=False)
        ep = [{"seg": j, "s0_m": float(sim.starts[j]), "s1_m": float(sim.starts[j] + sim.lengths[j]),
               "t0": float(t0), "t1": float(min(t1, sim.t_end))}
              for j, sc in enumerate(sim.sched) for t0, t1 in zip(sc.starts, sc.ends) if t0 < sim.t_end]
        pd.DataFrame(ep, columns=["seg", "s0_m", "s1_m", "t0", "t1"]).to_csv(td / "episodes.csv", index=False)
        pd.DataFrame(sim.unsafe_log, columns=["t", "vid", "seg", "v", "realized_notice_s"]).to_csv(
            td / "unsafe_events.csv", index=False)
        write_json(td / "line.json", {"lap_length_m": sim.L, "policy": a.policy, "seed": a.seed,
                                      "rewarn_each_pass": sim.rewarn})
        print(f"trajectoires : {td}")
    print(json.dumps({k: res[k] for k in ("policy", "rewarn_each_pass", "hits", "unsafe", "exposure",
                                          "repeat_share", "warned_share", "mean_lap_s",
                                          "false_slowdowns_per_km", "monitor_alarm_by", "detection_delay_s")},
                     default=str))
    print(f"résultat : {out}")


if __name__ == "__main__":
    main()
