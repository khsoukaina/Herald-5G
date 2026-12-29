"""Loi vitesse / préavis, budget de risque le long de la ligne, tables de vitesse par politique."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

NEG = -1e9  # « aucun avertissement »


def v_star(q, v0, vmax, a_c, t_p):
    """Vitesse sûre pour un quantile de préavis q (s) : v0 + a_c (q - t_p), bornée à [v0, vmax]."""
    q = np.asarray(q, dtype=float)
    return np.clip(v0 + a_c * (q - t_p), v0, vmax)


def eps_grid(cfg: dict) -> np.ndarray:
    h = cfg["herald"]
    return np.r_[0.0, np.logspace(math.log10(float(h["eps_grid_min"])), 0.0, int(h["eps_grid_n"]))]


def src_key(source: str, param: float | None = None) -> str:
    return source if param is None or source in ("reactive", "fleet") else f"{source}@{float(param):g}"


def policy_sources(cfg: dict, policy: dict) -> list[str]:
    keys = []
    for s in policy.get("sources", []):
        if s == "guard":
            keys.append(src_key("guard", cfg["herald"]["guard_fraction"]))
        elif s == "predictive":
            from herald.config import paths
            from herald.predictor import operating_theta
            keys.append(src_key("predictive", operating_theta(cfg["herald"]["predictive_theta"], paths(cfg))))
        else:
            keys.append(s)
    return keys


def notice_wide(notice: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par événement, une colonne par source (préavis en secondes)."""
    n = notice.copy()
    n["key"] = [src_key(s, p if s not in ("reactive",) else None) for s, p in zip(n["source"], n["param"])]
    wide = n.pivot_table(index="event_id", columns="key", values="notice_s", aggfunc="first")
    meta = n.groupby("event_id")[["cluster", "seg_id"]].first()
    return wide.join(meta)


def fleet_samples(n: int, headway_s: float, T_c: float, relay_s: float, rng) -> np.ndarray:
    """Préavis de flotte : la navette de tête a vu la dégradation (probabilité exp(-h/T_c)) → h - relais."""
    seen = rng.random(n) < math.exp(-float(headway_s) / max(float(T_c), 1e-9))
    return np.where(seen, float(headway_s) - float(relay_s), NEG)


def combined_by_cluster(cfg, wide: pd.DataFrame, keys: list[str], headway_s, T_c, rng) -> dict:
    cols = [k for k in keys if k != "fleet"]
    missing = [k for k in cols if k not in wide.columns]
    if missing:
        raise KeyError(f"sources absentes des échantillons de préavis : {missing}")
    M = wide[cols].to_numpy(float) if cols else np.full((len(wide), 0), NEG)
    M = np.nan_to_num(M, nan=NEG)
    if "fleet" in keys:
        f = fleet_samples(len(wide), headway_s, T_c, cfg["fleet"]["relay_delay_s"], rng)
        M = np.c_[M, f]
    comb = M.max(axis=1) if M.shape[1] else np.full(len(wide), NEG)
    out = {"__all__": comb}
    for c, idx in wide.groupby("cluster").indices.items():
        out[int(c)] = comb[idx]
    return out


def allocate(lengths, p, Q, V_of_q, rho, grid):
    """Choisit ε_j par segment pour minimiser Σ ℓ_j / v_j sous Σ p_j ε_j ≤ ρ (relaxation lagrangienne).

    Q : matrice (segments × grille) des quantiles de préavis ; V_of_q : fonction quantile -> vitesse.
    """
    V = V_of_q(Q)
    T = lengths[:, None] / V
    risk_grid = p[:, None] * grid[None, :]

    def choose(lam):
        idx = np.argmin(T + lam * risk_grid, axis=1)
        return idx, float(risk_grid[np.arange(len(p)), idx].sum())

    idx, r = choose(0.0)
    if r <= rho:
        return idx
    lo, hi = 0.0, 1.0
    while choose(hi)[1] > rho and hi < 1e15:
        hi *= 10.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if choose(mid)[1] > rho:
            lo = mid
        else:
            hi = mid
    return choose(hi)[0]


def build_speed_table(cfg: dict, policy_name: str, segments: pd.DataFrame, notice: pd.DataFrame | None,
                      T_c: float, rho: float | None = None, headway_s: float | None = None,
                      latency_ref_s: float | None = None, seed: int = 0) -> pd.DataFrame:
    sh = cfg["shuttle"]
    v0, vmax, a_c, t_p = float(sh["v0"]), float(sh["v_max"]), float(sh["a_c"]), float(sh["t_p"])
    pol = cfg["policies"][policy_name]
    rho = float(cfg["herald"]["default_rho"] if rho is None else rho)
    headway_s = float(cfg["sim"]["headway_s"] if headway_s is None else headway_s)
    seg = segments[["seg_id", "s_start", "s_end", "length", "p_deg", "cluster", "rtt_p95"]].copy()
    seg["eps"] = np.nan
    seg["nu_s"] = np.nan
    kind = pol["kind"]

    if kind == "fixed":
        seg["v_cap"] = vmax if pol["speed"] == "v_max" else v0 if pol["speed"] == "v0" else float(pol["speed"])
        return seg

    if kind == "latency_rule":
        ref = float(pol.get("ref_latency_s", 0.2) if latency_ref_s is None else latency_ref_s)
        lat = seg["rtt_p95"].fillna(seg["rtt_p95"].median()).fillna(ref * 1000.0).to_numpy(float) / 1000.0
        seg["v_cap"] = np.minimum(vmax, vmax * ref / np.maximum(lat, ref))
        seg["v_cap"] = seg["v_cap"].clip(lower=v0)
        return seg

    if kind != "herald":
        raise ValueError(f"type de politique inconnu : {kind}")
    if notice is None or notice.empty:
        raise RuntimeError("échantillons de préavis absents : lancez 30_compose_notice.py")

    rng = np.random.default_rng(seed)
    keys = policy_sources(cfg, pol)
    wide = notice_wide(notice)
    comb = combined_by_cluster(cfg, wide, keys, headway_s, T_c, rng)
    min_ev = int(cfg["traces"]["min_events_per_cluster"])
    grid = eps_grid(cfg)

    def qvec(arr):
        return np.quantile(arr, grid, method="lower")

    q_all = qvec(comb["__all__"])
    Q = np.vstack([qvec(comb[int(c)]) if int(c) in comb and len(comb[int(c)]) >= min_ev else q_all
                   for c in seg["cluster"]])
    lengths = seg["length"].to_numpy(float)
    p = seg["p_deg"].to_numpy(float)
    free_eps1 = bool(cfg["herald"].get("eps1_free", True))

    def v_of_q(q):          # ε = 1 : pas de promesse, donc pas de contrainte de vitesse
        v = v_star(q, v0, vmax, a_c, t_p)
        return np.where((grid >= 1.0)[None, :], vmax, v) if free_eps1 and np.ndim(v) == 2 else v

    if pol.get("budget", "optimal") == "uniform":
        eps_u = min(1.0, rho / max(p.sum(), 1e-12))
        idx = np.full(len(seg), int(np.searchsorted(grid, eps_u, side="right") - 1))
    else:
        idx = allocate(lengths, p, Q, v_of_q, rho, grid)
    rows = np.arange(len(seg))
    seg["eps"] = grid[idx]
    seg["nu_s"] = Q[rows, idx]
    seg["v_cap"] = v_star(seg["nu_s"].to_numpy(float), v0, vmax, a_c, t_p)
    if free_eps1:
        free = grid[idx] >= 1.0
        seg.loc[free, "v_cap"] = vmax
        seg.loc[free, "nu_s"] = np.nan      # rien de promis : le moniteur ne teste pas ces tronçons
    return seg
