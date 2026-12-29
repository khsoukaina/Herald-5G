"""Traces radio : chargement, passages, projection sur la ligne, dégradations, segments, persistance."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from .config import resolve

R_EARTH = 6371000.0


# ---------------------------------------------------------------------------
# Chargement
# ---------------------------------------------------------------------------
def _to_seconds(series: pd.Series, fmt: str) -> pd.Series:
    if fmt == "seconds":
        return pd.to_numeric(series, errors="coerce").astype(float)
    if fmt == "ms":
        return pd.to_numeric(series, errors="coerce").astype(float) / 1000.0
    if fmt == "datetime":
        dt = pd.to_datetime(series, errors="coerce", utc=True)
        return (dt - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
    raise ValueError(f"time_format inconnu : {fmt}")


def load_raw(tcfg: dict) -> pd.DataFrame:
    cols = tcfg["columns"]
    frames = []
    for f in tcfg["files"]:
        p = resolve(f)
        if not p.exists():
            raise FileNotFoundError(f"trace introuvable : {p}")
        if p.suffix.lower() in (".parquet", ".pq"):
            raw = pd.read_parquet(p)
        else:
            raw = pd.read_csv(p, sep=tcfg.get("sep", ","))
        out = pd.DataFrame(index=raw.index)
        out["t"] = _to_seconds(raw[cols["time"]], cols.get("time_format", "seconds"))
        out["lat"] = pd.to_numeric(raw[cols["lat"]], errors="coerce")
        out["lon"] = pd.to_numeric(raw[cols["lon"]], errors="coerce")
        for key in ("rtt_ms", "ul_mbps"):
            c = cols.get(key)
            out[key] = pd.to_numeric(raw[c], errors="coerce") if c and c in raw.columns else np.nan
        for c in cols.get("features") or []:
            if c in raw.columns:
                out[f"f_{c}"] = pd.to_numeric(raw[c], errors="coerce")
        rc = cols.get("run_id")
        out["run_raw"] = raw[rc].astype(str) if rc and rc in raw.columns else ""
        out["file"] = p.name
        frames.append(out)
    df = pd.concat(frames, ignore_index=True)
    df = df.dropna(subset=["t", "lat", "lon"])
    df = df.sort_values(["file", "run_raw", "t"]).reset_index(drop=True)
    return df


def assign_runs(df: pd.DataFrame, gap_s: float) -> pd.DataFrame:
    key = df["file"].astype(str) + "|" + df["run_raw"].astype(str)
    dt = df["t"].diff()
    new = (key != key.shift()) | (dt > gap_s) | (dt < 0)
    df = df.copy()
    df["run_id"] = new.cumsum().astype(int) - 1
    return df


def resample(df: pd.DataFrame, hz: float | None) -> pd.DataFrame:
    if not hz:
        return df.drop(columns=["file", "run_raw"], errors="ignore").reset_index(drop=True)
    step = 1.0 / float(hz)
    d = df.drop(columns=["file", "run_raw"], errors="ignore").copy()
    d["tb"] = np.floor(d["t"] / step) * step
    num = [c for c in d.columns if c not in ("run_id", "tb")]
    agg = d.groupby(["run_id", "tb"], as_index=False)[num].mean()
    agg["t"] = agg["tb"]
    agg = agg.drop(columns=["tb"]).sort_values(["run_id", "t"]).reset_index(drop=True)
    return agg


# ---------------------------------------------------------------------------
# Projection sur la ligne
# ---------------------------------------------------------------------------
def add_xy(df: pd.DataFrame) -> tuple[pd.DataFrame, float, float]:
    lat0, lon0 = float(df["lat"].mean()), float(df["lon"].mean())
    df = df.copy()
    df["x"] = np.radians(df["lon"] - lon0) * R_EARTH * math.cos(math.radians(lat0))
    df["y"] = np.radians(df["lat"] - lat0) * R_EARTH
    return df, lat0, lon0


def run_lengths(df: pd.DataFrame, max_jump_m: float = 100.0) -> pd.Series:
    def _len(g):
        dx, dy = np.diff(g["x"].to_numpy()), np.diff(g["y"].to_numpy())
        step = np.hypot(dx, dy)
        return float(step[step < max_jump_m].sum())

    return df.groupby("run_id").apply(_len, include_groups=False)


def build_reference(df: pd.DataFrame, ref_run: int, step_m: float = 5.0):
    r = df[df["run_id"] == ref_run].sort_values("t")
    x, y = r["x"].to_numpy(), r["y"].to_numpy()
    d = np.r_[0.0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
    keep = np.r_[True, np.diff(d) > 1e-6]
    x, y, d = x[keep], y[keep], d[keep]
    if len(d) < 2:
        raise ValueError("passage de référence trop court")
    L = float(d[-1])
    s = np.arange(0.0, L, step_m)
    return np.interp(s, d, x), np.interp(s, d, y), s, L


def project(df: pd.DataFrame, ref, max_offroute_m: float) -> pd.DataFrame:
    rx, ry, rs, L = ref
    tree = cKDTree(np.c_[rx, ry])
    dist, idx = tree.query(np.c_[df["x"].to_numpy(), df["y"].to_numpy()])
    df = df.copy()
    df["s"] = rs[idx]
    df["offroute_m"] = dist
    df = df[df["offroute_m"] <= max_offroute_m].reset_index(drop=True)
    return df


# ---------------------------------------------------------------------------
# Dégradations
# ---------------------------------------------------------------------------
def flag_bad(df: pd.DataFrame, req: dict) -> np.ndarray:
    bad = np.zeros(len(df), dtype=bool)
    if req.get("rtt_ms") is not None and df["rtt_ms"].notna().any():
        bad |= (df["rtt_ms"] >= float(req["rtt_ms"])).to_numpy()
    if req.get("ul_mbps") is not None and df["ul_mbps"].notna().any():
        bad |= (df["ul_mbps"] <= float(req["ul_mbps"])).to_numpy()
    return bad


def guard_condition(df: pd.DataFrame, req: dict, fraction: float) -> np.ndarray:
    """Seuil de garde : RTT >= fraction × exigence, ou débit <= exigence / fraction."""
    c = np.zeros(len(df), dtype=bool)
    if req.get("rtt_ms") is not None and df["rtt_ms"].notna().any():
        c |= (df["rtt_ms"] >= fraction * float(req["rtt_ms"])).to_numpy()
    if req.get("ul_mbps") is not None and df["ul_mbps"].notna().any():
        c |= (df["ul_mbps"] <= float(req["ul_mbps"]) / fraction).to_numpy()
    return c


def detect_events(df: pd.DataFrame, min_bad_s: float):
    """Dégradations soutenues : retourne (tableau des événements, masque des échantillons concernés)."""
    rows = []
    in_ev = np.zeros(len(df), dtype=bool)
    for rid, g in df.groupby("run_id", sort=False):
        pos = g.index.to_numpy()
        b = g["bad"].to_numpy()
        t = g["t"].to_numpy()
        s = g["s"].to_numpy()
        n = len(t)
        if n < 2:
            continue
        dt = float(np.median(np.diff(t)))
        i = 0
        while i < n:
            if not b[i]:
                i += 1
                continue
            j = i
            while j + 1 < n and b[j + 1] and (t[j + 1] - t[j]) <= 3 * dt:
                j += 1
            if t[j] - t[i] + dt >= min_bad_s:
                rows.append({"run_id": int(rid), "t_d": float(t[i]), "t_end": float(t[j] + dt), "s_d": float(s[i])})
                in_ev[pos[i] : pos[j] + 1] = True
            i = j + 1
    ev = pd.DataFrame(rows, columns=["run_id", "t_d", "t_end", "s_d"])
    ev.insert(0, "event_id", np.arange(len(ev), dtype=int))
    return ev, in_ev


# ---------------------------------------------------------------------------
# Segments, passages, persistance
# ---------------------------------------------------------------------------
def add_visits(df: pd.DataFrame, seg_m: float) -> pd.DataFrame:
    df = df.copy()
    df["seg_id"] = np.floor(df["s"] / seg_m).astype(int)
    change = (df["run_id"] != df["run_id"].shift()) | (df["seg_id"] != df["seg_id"].shift())
    df["visit_id"] = change.cumsum().astype(int) - 1
    return df


def visit_table(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby("visit_id").agg(
        run_id=("run_id", "first"),
        seg_id=("seg_id", "first"),
        t_enter=("t", "first"),
        t_exit=("t", "last"),
        degraded=("in_event", "max"),
        n=("t", "size"),
    ).reset_index()


def segment_table(df: pd.DataFrame, visits: pd.DataFrame, L: float, seg_m: float) -> pd.DataFrame:
    n_seg = int(math.ceil(L / seg_m))
    seg = pd.DataFrame({"seg_id": np.arange(n_seg)})
    seg["s_start"] = seg["seg_id"] * seg_m
    seg["s_end"] = np.minimum((seg["seg_id"] + 1) * seg_m, L)
    seg["length"] = seg["s_end"] - seg["s_start"]
    vs = visits.groupby("seg_id").agg(n_visits=("degraded", "size"), n_deg=("degraded", "sum"))
    seg = seg.merge(vs, left_on="seg_id", right_index=True, how="left")
    seg[["n_visits", "n_deg"]] = seg[["n_visits", "n_deg"]].fillna(0).astype(int)
    p_glob = float(seg["n_deg"].sum() / max(seg["n_visits"].sum(), 1))
    seg["p_deg"] = np.where(seg["n_visits"] > 0, seg["n_deg"] / seg["n_visits"].clip(lower=1), p_glob)
    seg["p_from_global"] = seg["n_visits"] == 0
    stats = df.groupby("seg_id").agg(rtt_p95=("rtt_ms", lambda x: x.quantile(0.95)),
                                     ul_p05=("ul_mbps", lambda x: x.quantile(0.05)))
    seg = seg.merge(stats, left_on="seg_id", right_index=True, how="left")
    return seg


def cluster_segments(seg: pd.DataFrame, k: int, seed: int) -> np.ndarray:
    from sklearn.cluster import KMeans

    feats = seg[["p_deg", "rtt_p95", "ul_p05"]].copy()
    feats = feats.loc[:, feats.notna().any()]
    feats = feats.fillna(feats.median())
    X = feats.to_numpy(dtype=float)
    sd = X.std(axis=0)
    sd[sd == 0] = 1.0
    X = (X - X.mean(axis=0)) / sd
    k = int(max(1, min(k, len(seg))))
    if k == 1:
        return np.zeros(len(seg), dtype=int)
    return KMeans(n_clusters=k, n_init=10, random_state=seed).fit_predict(X)


def persistence(visits: pd.DataFrame, min_gap_s: float, fallback_s: float) -> dict:
    """Ajuste P(encore dégradé au passage suivant | dégradé maintenant) ≈ exp(-Δt / T_c)."""
    gaps, ys = [], []
    for _, g in visits.sort_values("t_enter").groupby("seg_id"):
        d = g["degraded"].to_numpy().astype(bool)
        te = g["t_enter"].to_numpy()
        for i in range(len(g) - 1):
            gap = te[i + 1] - te[i]
            if d[i] and gap >= min_gap_s:
                gaps.append(gap)
                ys.append(int(d[i + 1]))
    n = len(gaps)
    if n < 20:
        return {"T_c_s": float(fallback_s), "n_pairs": n, "reliable": False,
                "note": "trop peu de passages répétés : valeur de secours de la configuration"}
    gaps_a, y = np.asarray(gaps, float), np.asarray(ys, float)
    Ts = np.logspace(0, 6, 600)
    ll = []
    for T in Ts:
        p = np.exp(-gaps_a / T)
        ll.append(np.sum(y * np.log(np.clip(p, 1e-12, 1)) + (1 - y) * np.log(np.clip(1 - p, 1e-12, 1))))
    T_best = float(Ts[int(np.argmax(ll))])
    return {"T_c_s": T_best, "n_pairs": n, "reliable": True, "persist_rate": float(y.mean()),
            "median_gap_s": float(np.median(gaps_a))}


def split_runs(df: pd.DataFrame, test_fraction: float) -> dict:
    starts = df.groupby("run_id")["t"].min().sort_values()
    runs = list(starts.index)
    if len(runs) < 2:
        return {r: "train" for r in runs}
    n_test = max(1, int(round(test_fraction * len(runs))))
    test = set(runs[-n_test:])
    return {r: ("test" if r in test else "train") for r in runs}
