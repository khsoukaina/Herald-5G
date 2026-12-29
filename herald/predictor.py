"""Prédicteur de dégradation de type NWDAF : probabilité qu'une dégradation commence dans les H prochaines secondes."""
from __future__ import annotations

import numpy as np
import pandas as pd

WINDOWS = (3, 10)


def make_features(df: pd.DataFrame) -> pd.DataFrame:
    base = [c for c in ["rtt_ms", "ul_mbps"] + [c for c in df.columns if c.startswith("f_")]
            if df[c].notna().any()]
    out = pd.DataFrame(index=df.index)
    g = df.groupby("run_id", sort=False)
    for c in base:
        out[c] = df[c]
        for w in WINDOWS:
            out[f"{c}_m{w}"] = g[c].transform(lambda x, w=w: x.rolling(w, min_periods=1).mean())
            out[f"{c}_sd{w}"] = g[c].transform(lambda x, w=w: x.rolling(w, min_periods=2).std())
        out[f"{c}_d1"] = g[c].diff()
    dt = g["t"].diff()
    ds = g["s"].diff()
    out["speed"] = (ds / dt).where((dt > 0) & (ds.abs() < 100)).clip(-50, 50)
    out["s_pos"] = df["s"]
    return out


def make_labels(df: pd.DataFrame, events: pd.DataFrame, horizon_s: float) -> np.ndarray:
    y = np.zeros(len(df), dtype=np.int8)
    if events.empty:
        return y
    ev = {rid: np.sort(g["t_d"].to_numpy()) for rid, g in events.groupby("run_id")}
    for rid, g in df.groupby("run_id"):
        td = ev.get(rid)
        if td is None or len(td) == 0:
            continue
        t = g["t"].to_numpy()
        k = np.searchsorted(td, t, side="right")
        nxt = np.where(k < len(td), td[np.minimum(k, len(td) - 1)], np.inf)
        y[g.index.to_numpy()] = ((nxt - t) <= horizon_s).astype(np.int8)
    return y


# Candidats comparés par 22_train_predictor.py (predictor.model: auto). Tous voient les mêmes variables.
CANDIDATES = ("gbm", "logreg", "random_forest", "extra_trees", "hgb", "lightgbm", "xgboost", "catboost", "mlp")


def _impute_scale(est, scale: bool):
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    steps = [SimpleImputer(strategy="median")] + ([StandardScaler()] if scale else []) + [est]
    return make_pipeline(*steps)


def new_model(seed: int, name: str = "lightgbm"):
    """Renvoie (modèle, nom) ; lève ImportError si la bibliothèque du candidat n'est pas installée."""
    if name == "logreg":
        from sklearn.linear_model import LogisticRegression
        return _impute_scale(LogisticRegression(max_iter=2000, class_weight="balanced"), True), name
    if name == "random_forest":
        from sklearn.ensemble import RandomForestClassifier
        return _impute_scale(RandomForestClassifier(n_estimators=300, min_samples_leaf=5, class_weight="balanced_subsample",
                                                    n_jobs=-1, random_state=seed), False), name
    if name == "extra_trees":
        from sklearn.ensemble import ExtraTreesClassifier
        return _impute_scale(ExtraTreesClassifier(n_estimators=300, min_samples_leaf=5, class_weight="balanced_subsample",
                                                  n_jobs=-1, random_state=seed), False), name
    if name == "hgb":
        from sklearn.ensemble import HistGradientBoostingClassifier
        return HistGradientBoostingClassifier(max_iter=400, learning_rate=0.05, class_weight="balanced",
                                              random_state=seed), name
    if name == "gbm":
        from sklearn.ensemble import GradientBoostingClassifier
        return _impute_scale(GradientBoostingClassifier(n_estimators=300, learning_rate=0.05, max_depth=3,
                                                        subsample=0.8, random_state=seed), False), name
    if name == "lightgbm":
        from lightgbm import LGBMClassifier
        return LGBMClassifier(n_estimators=400, learning_rate=0.05, num_leaves=31, class_weight="balanced",
                              random_state=seed, verbose=-1), name
    if name == "xgboost":
        from xgboost import XGBClassifier
        return XGBClassifier(n_estimators=400, learning_rate=0.05, max_depth=6, subsample=0.8, colsample_bytree=0.8,
                             eval_metric="logloss", random_state=seed, n_jobs=-1), name
    if name == "catboost":
        from catboost import CatBoostClassifier
        return CatBoostClassifier(iterations=400, learning_rate=0.05, depth=6, auto_class_weights="Balanced",
                                  random_seed=seed, verbose=False), name
    if name == "mlp":
        from sklearn.neural_network import MLPClassifier
        return _impute_scale(MLPClassifier(hidden_layer_sizes=(64, 32), max_iter=300, early_stopping=True,
                                           random_state=seed), True), name
    raise ValueError(f"modèle inconnu : {name}")


def min_lead_s(cfg: dict) -> float:
    """Préavis utile minimal. « auto » : temps pour réagir puis freiner confortablement de v_max à v0,
    t_p + (v_max - v0) / a_c ; sinon le nombre fixé dans predictor.min_lead_s."""
    v = cfg["predictor"].get("min_lead_s", "auto")
    if v not in (None, "auto"):
        return float(v)
    s = cfg["shuttle"]
    return float(s["t_p"]) + max(0.0, float(s["v_max"]) - float(s["v0"])) / float(s["a_c"])


def operating_theta(value, P: dict, default: float = 0.5) -> float:
    """Seuil de fonctionnement du prédicteur : un nombre fixé dans la config, ou « auto » = le θ*
    choisi en validation par 22_train_predictor.py (data/predictor/metrics.json)."""
    if value not in (None, "auto"):
        return float(value)
    try:
        import json
        with open(P["pred_metrics"], encoding="utf-8") as f:
            t = json.load(f).get("theta_at_budget_validation")
        if t is not None and np.isfinite(float(t)):
            return round(float(t), 2)
    except (OSError, ValueError, TypeError):
        pass
    return default


def alarm_starts(t: np.ndarray, score: np.ndarray, theta: float, refractory_s: float) -> np.ndarray:
    on = np.nan_to_num(score, nan=-1.0) >= theta
    starts, prev, last = [], False, -np.inf
    for ti, oi in zip(t, on):
        if oi and not prev and ti - last >= refractory_s:
            starts.append(ti)
            last = ti
        prev = oi
    return np.asarray(starts, dtype=float)
