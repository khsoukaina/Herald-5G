"""Entrées « réelles » pour la boucle SUMO (options de 41_run_closed_loop.py) :

- bench_notice : préavis mesurés sur le banc free5GC pendant le rejeu (bench/14, définition « trace »),
  au lieu des préavis calculés hors ligne par 30_compose_notice.py ;
- bench_fa : fausses alertes par km mesurées sur le banc pendant le rejeu ;
- pass_schedule : calendrier des dégradations tiré des vrais passages Berlin (état observé à chaque passage,
  maintenu jusqu'au passage suivant du même opérateur), au lieu du modèle stochastique (p_deg, T_c).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

SRC_MAP = {"reactive_bench": "reactive", "guard": "guard", "predictive_bench": "predictive"}


def bench_notice(P: dict, neg: float) -> pd.DataFrame:
    if not P["bench_replay"].exists():
        raise SystemExit(f"{P['bench_replay']} absent : lancez le rejeu (11) puis bench/14_bench_summary.py")
    rp = pd.read_csv(P["bench_replay"])
    if "event_def" not in rp.columns or not (rp["event_def"] == "trace").any():
        raise SystemExit("préavis du banc calculés avec l'ancienne définition (ping seul) : "
                         "relancez bench/14_bench_summary.py corrigé")
    rp = rp[(rp["event_def"] == "trace") & rp["source"].isin(SRC_MAP)].copy()
    ev = pd.read_parquet(P["events"])[["event_id", "cluster"]]
    rp = rp.merge(ev, on="event_id", how="left")
    out = pd.DataFrame({"event_id": rp["event_id"].astype(int), "source": rp["source"].map(SRC_MAP),
                        "param": rp["param"].astype(float),
                        "notice_s": rp["notice_s"].astype(float).fillna(neg),
                        "cluster": rp["cluster"].fillna(-1).astype(int)})
    return out


def bench_fa(P: dict) -> dict:
    """Clé de source (comme dans la config) -> fausses alertes par km sur le banc."""
    p = P["bench_dir"] / "bench_replay_fa.csv"
    if not p.exists():
        return {}
    fa = pd.read_csv(p)
    out = {}
    for _, r in fa.iterrows():
        s = SRC_MAP.get(r["source"])
        if s is None or not np.isfinite(r["per_km"]):
            continue
        # mêmes clés que 41 pour les fausses alertes hors ligne (« reactive@1 » n'est pas utilisé par la simulation)
        out[f"{s}@{float(r['param']):g}"] = float(r["per_km"])
    return out


def run_files(P: dict, cfg: dict | None) -> pd.DataFrame:
    """run_id -> fichier de traces (opérateur), avec la même numérotation que 21_prepare_traces.py."""
    cache = P["samples"].parent / "run_files.csv"
    if cache.exists():
        return pd.read_csv(cache)
    if cfg is None:
        raise SystemExit("run_files : config nécessaire pour retrouver le fichier de chaque passage")
    from . import traces as tr
    tc = cfg["traces"]
    df = tr.assign_runs(tr.load_raw(tc), float(tc["run_gap_s"]))
    rf = df.groupby("run_id")["file"].first().reset_index()
    tmp = cache.with_suffix(f".tmp{np.random.randint(1 << 30)}")
    rf.to_csv(tmp, index=False)
    tmp.replace(cache)
    return rf


def pass_schedule(P: dict, J: int, horizon: float, seed: int, operator: str | None = None,
                  cap_s: float = 3600.0, min_gap_s: float = 60.0, cfg: dict | None = None):
    """Calendrier par segment tiré des passages réels d'un opérateur (un fichier de traces).

    Chaque passage réel k fixe l'état (dégradé ou non) des segments qu'il a traversés ; cet état est maintenu
    pendant l'écart réel jusqu'au passage suivant du même opérateur (borné à [min_gap_s, cap_s], pour ne pas
    garder une dégradation toute une nuit). La simulation démarre à un passage tiré au hasard (graine) et
    reprend au premier passage après le dernier. La graine choisit aussi l'opérateur si operator est vide.
    """
    from .sim import Schedule

    vis = pd.read_parquet(P["visits"])
    rf = run_files(P, cfg)
    vis = vis.merge(rf, on="run_id", how="left")
    files = sorted(vis["file"].dropna().unique())
    if operator:
        files = [f for f in files if operator in f]
        if not files:
            raise SystemExit(f"aucun fichier de traces ne contient « {operator} »")
    f = files[(int(seed) - 1) % len(files)]
    v = vis[vis["file"] == f]
    runs = v.groupby("run_id")["t_enter"].min().sort_values()
    rid, t0 = runs.index.to_list(), runs.to_numpy(float)
    n = len(rid)
    if n < 2:
        raise SystemExit(f"{f} : moins de 2 passages, calendrier impossible")
    gaps = np.diff(t0)
    med = float(np.median(gaps))
    gaps = np.clip(np.append(gaps, med), min_gap_s, cap_s)
    deg = {r: set(g.loc[g["degraded"].astype(bool), "seg_id"].astype(int)) for r, g in v.groupby("run_id")}
    seen = {r: set(g["seg_id"].astype(int)) for r, g in v.groupby("run_id")}
    rng = np.random.default_rng(int(seed))
    k = int(rng.integers(n))
    k_start = rid[k]
    state = np.zeros(J, dtype=bool)
    starts = [[] for _ in range(J)]
    ends = [[] for _ in range(J)]
    tau, used = 0.0, 0
    while tau < horizon:
        r = rid[k]
        for j in seen[r]:
            if 0 <= j < J:
                state[j] = j in deg[r]
        d = float(gaps[k])
        for j in np.flatnonzero(state):
            if ends[j] and abs(ends[j][-1] - tau) < 1e-6:
                ends[j][-1] = tau + d
            else:
                starts[j].append(tau)
                ends[j].append(tau + d)
        tau += d
        used += 1
        k = (k + 1) % n
    sched = [Schedule(starts[j], ends[j]) for j in range(J)]
    frac = np.array([sum(e - s for s, e in zip(starts[j], ends[j])) for j in range(J)]) / max(tau, 1e-9)
    info = {"file": f, "n_passes": n, "start_run": int(k_start), "passes_used": used,
            "median_gap_s": med, "cap_s": float(cap_s), "mean_degraded_fraction": float(frac.mean())}
    return sched, info
