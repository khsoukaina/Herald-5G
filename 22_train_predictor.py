#!/usr/bin/env python3
"""Étape 22 : prédicteur de dégradation de type NWDAF.

1. Choix du modèle (predictor.model: auto) : chaque candidat de predictor.candidates est entraîné sur les
   premiers passages d'entraînement et jugé sur les derniers (validation, dans l'ordre du temps). Le gagnant
   est celui qui prévient le plus de dégradations avec au moins min_lead_s d'avance, sous le budget de fausses
   alertes (fa_budget_per_km) ; à égalité, la meilleure précision moyenne (PR-AUC). Les passages de test
   ne servent JAMAIS au choix.
2. Le gagnant est réentraîné sur tous les passages d'entraînement, puis évalué sur les passages de test.

Sorties : data/predictor/model_selection.csv (et results/tables/), préavis brut de chaque dégradation de test
pour chaque seuil θ, fausses alertes par km, métriques, et le modèle (data/predictor/model.pkl) chargé par le
NWDAF du banc (bench/07_nwdaf.py).
"""
import argparse
import pickle
import time

import numpy as np
import pandas as pd

from herald.config import ensure_parent, load_config, paths, write_json
from herald import predictor as pr


def path_km(g):
    step = np.hypot(np.diff(g["x"].to_numpy()), np.diff(g["y"].to_numpy()))
    return float(step[step < 100].sum()) / 1000.0


def fit(model, name, X, y):
    if name in ("xgboost", "gbm"):   # pas de class_weight : poids équilibrés
        pos = max(int(y.sum()), 1)
        w = np.where(y == 1, (len(y) - pos) / pos, 1.0)
        if name == "gbm":
            model.fit(X, y, gradientboostingclassifier__sample_weight=w)
        else:
            model.fit(X, y, sample_weight=w)
    else:
        model.fit(X, y)
    # une seule ligne à la fois dans le NWDAF : le parallélisme ne fait que ralentir la prédiction
    est = model.steps[-1][1] if hasattr(model, "steps") else model
    if hasattr(est, "n_jobs"):
        est.n_jobs = 1
    return model


def event_metrics(df, mask, score, events, theta, W, refractory, min_lead):
    """Part des dégradations prévenues avec au moins min_lead s d'avance, avance médiane, fausses alertes / km."""
    warned, leads, n_ev, n_fa, km = 0, [], 0, 0, 0.0
    sub = df[mask]
    for rid, g in sub.groupby("run_id"):
        idx = g.index.to_numpy()
        starts = pr.alarm_starts(g["t"].to_numpy(), score[idx], theta, refractory)
        evr = events.loc[events["run_id"] == rid].sort_values("t_d")
        km += path_km(g)
        wins = [(float(d_) - W, float(e_)) for d_, e_ in zip(evr["t_d"], evr["t_end"])]
        n_fa += sum(1 for ta in starts if not any(w0 <= ta <= w1 for w0, w1 in wins))
        prev_end = -np.inf
        for t_d, t_e in zip(evr["t_d"].to_numpy(float), evr["t_end"].to_numpy(float)):
            n_ev += 1
            lo, prev_end = max(t_d - W, prev_end), max(prev_end, t_e)
            cand = starts[(starts >= lo) & (starts <= t_d - min_lead)]
            if len(cand):
                warned += 1
                leads.append(t_d - cand.min())
    return {"recall": warned / n_ev if n_ev else np.nan, "lead_median_s": float(np.median(leads)) if leads else np.nan,
            "fa_per_km": n_fa / km if km > 0 else np.nan, "n_events": n_ev}


VAL_SCORES = {}


def select_model(cfg, df, X, y, events, train, seed):
    pc = cfg["predictor"]
    W, refr = float(cfg["notice"]["max_lookback_s"]), float(pc["refractory_s"])
    min_lead, budget = pr.min_lead_s(cfg), float(pc.get("fa_budget_per_km", 1.0))
    print(f"préavis utile minimal : {min_lead:.2f} s (predictor.min_lead_s = {pc.get('min_lead_s', 'auto')})")
    runs = (df[train].groupby("run_id")["t"].min().sort_values().index.to_numpy())
    n_val = max(1, int(round(len(runs) * float(pc.get("validation_fraction", 0.25)))))
    if len(runs) < 2:
        print("ATTENTION : un seul passage d'entraînement, pas de validation possible ; LightGBM par défaut")
        return "lightgbm", pd.DataFrame()
    val_runs = set(runs[-n_val:])
    is_val = df["run_id"].isin(val_runs).to_numpy() & train
    is_fit = train & ~is_val
    n_val_ev = int(events[events["run_id"].isin(val_runs)].shape[0]) if "run_id" in events else -1
    min_ev = int(pc.get("min_validation_events", 20))
    print(f"validation : {len(val_runs)} passage(s), {n_val_ev} dégradation(s)")
    if 0 <= n_val_ev < min_ev:
        print(f"ATTENTION : moins de {min_ev} dégradations en validation : le choix du modèle n'est PAS fiable "
              "(plus de passages nécessaires)")
    rows = []
    try:
        from sklearn.metrics import average_precision_score, roc_auc_score
    except ImportError:
        average_precision_score = roc_auc_score = None
    for name in pc.get("candidates", ["lightgbm", "xgboost", "catboost", "hgb", "gbm"]):
        try:
            model, _ = pr.new_model(seed, name)
        except ImportError:
            print(f"   {name:14s} ignoré (bibliothèque non installée)")
            continue
        if y[is_fit].sum() == 0 or y[is_val].sum() == 0:
            print("ATTENTION : pas assez de dégradations pour valider ; LightGBM par défaut")
            return "lightgbm", pd.DataFrame()
        t0 = time.perf_counter()
        fit(model, name, X[is_fit], y[is_fit])
        t_fit = time.perf_counter() - t0
        score = np.full(len(df), np.nan)
        score[is_val] = model.predict_proba(X[is_val])[:, 1]
        one = X[is_val].iloc[[0]]
        lat = []
        for _ in range(50):
            t1 = time.perf_counter()
            model.predict_proba(one)
            lat.append((time.perf_counter() - t1) * 1000)
        best = None
        for theta in np.round(np.arange(0.05, 0.96, 0.05), 2):
            m = event_metrics(df, is_val, score, events, float(theta), W, refr, min_lead)
            if np.isfinite(m["fa_per_km"]) and m["fa_per_km"] <= budget and (best is None or m["recall"] > best[1]["recall"]):
                best = (float(theta), m)
        ap = average_precision_score(y[is_val], score[is_val]) if average_precision_score else np.nan
        try:
            auc = roc_auc_score(y[is_val], score[is_val]) if roc_auc_score else np.nan
        except ValueError:
            auc = np.nan
        row = {"model": name, "pr_auc": ap, "roc_auc": auc,
               "theta_at_budget": best[0] if best else np.nan,
               "recall_at_budget": best[1]["recall"] if best else 0.0,
               "lead_median_s": best[1]["lead_median_s"] if best else np.nan,
               "fa_per_km": best[1]["fa_per_km"] if best else np.nan,
               "fit_s": t_fit, "infer_ms": float(np.median(lat)), "val_events": n_val_ev}
        rows.append(row)
        VAL_SCORES[name] = (y[is_val], score[is_val])
        print(f"   {name:14s} PR-AUC {ap:.3f}  prévenues {row['recall_at_budget']:.0%} (≥ {min_lead:g} s, "
              f"≤ {budget:g} FA/km, θ={row['theta_at_budget']})  inférence {row['infer_ms']:.2f} ms")
    tab = pd.DataFrame(rows)
    if tab.empty:
        return "lightgbm", tab
    max_ms = float(pc.get("max_infer_ms", 50))
    ok = tab[tab["infer_ms"] <= max_ms]
    ok = ok if not ok.empty else tab
    winner = ok.sort_values(["recall_at_budget", "pr_auc"], ascending=False).iloc[0]["model"]
    tab["selected"] = tab["model"] == winner
    return str(winner), tab.sort_values(["recall_at_budget", "pr_auc"], ascending=False)


def test_all(cfg, df, X, y, events, train, test, seed, sel):
    """Chaque candidat réentraîné sur tout l'entraînement et mesuré sur le test, à son θ de validation.
    Le choix est déjà fait sur la validation : ces colonnes servent seulement à montrer qu'il tient."""
    pc = cfg["predictor"]
    W, refr = float(cfg["notice"]["max_lookback_s"]), float(pc["refractory_s"])
    min_lead = pr.min_lead_s(cfg)
    from sklearn.metrics import average_precision_score
    out = []
    for _, r in sel.iterrows():
        model, _ = pr.new_model(seed, r["model"])
        fit(model, r["model"], X[train], y[train])
        score = np.full(len(df), np.nan)
        score[test] = model.predict_proba(X[test])[:, 1]
        theta = float(r["theta_at_budget"]) if pd.notna(r["theta_at_budget"]) else 0.5
        m = event_metrics(df, test, score, events, theta, W, refr, min_lead)
        out.append({"model": r["model"], "pr_auc_test": average_precision_score(y[test], score[test]),
                    "recall_test": m["recall"], "lead_median_test_s": m["lead_median_s"], "fa_per_km_test": m["fa_per_km"]})
        print(f"   test {r['model']:12s} PR-AUC {out[-1]['pr_auc_test']:.3f}  prévenues {m['recall']:.0%}  "
              f"avance médiane {m['lead_median_s']:.1f} s  FA {m['fa_per_km']:.2f}/km")
    return sel.merge(pd.DataFrame(out), on="model", how="left")


def plot_selection(sel, fig_dir, cfg):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sklearn.metrics import precision_recall_curve
    pc = cfg["predictor"]
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.8))
    order = list(sel["model"])
    win = sel.loc[sel["selected"], "model"].iloc[0]
    colors = {m: ("#1565c0" if m == win else c) for m, c in zip(order, ["#9e9e9e", "#f2a541", "#7fd39a", "#c39bd3",
                                                                       "#e57373", "#80cbc4", "#bcaaa4", "#90a4ae"])}
    ax = axes[0]
    for m in order:
        if m in VAL_SCORES:
            yt, sc = VAL_SCORES[m]
            prec, rec, _ = precision_recall_curve(yt, sc)
            ax.plot(rec, prec, color=colors[m], lw=2.4 if m == win else 1.2,
                    label=f"{m} (PR-AUC {sel.loc[sel['model'] == m, 'pr_auc'].iloc[0]:.2f})")
    ax.set_xlabel("recall")
    ax.set_ylabel("precision")
    ax.set_title("Precision-recall curves (validation)", fontsize=9)
    ax.legend(fontsize=7)
    x = np.arange(len(order))
    ax = axes[1]
    ax.bar(x - 0.2, 100 * sel["recall_at_budget"], 0.4, color=[colors[m] for m in order], label="validation")
    if "recall_test" in sel:
        ax.bar(x + 0.2, 100 * sel["recall_test"], 0.4, color=[colors[m] for m in order], alpha=0.45, hatch="//",
               label="test")
    ax.set_xticks(x, order, rotation=20, fontsize=8)
    ax.set_ylabel(f"degradations warned ≥ {pr.min_lead_s(cfg):.1f} s ahead (%)")
    ax.set_title(f"At ≤ {pc.get('fa_budget_per_km', 1):g} false alarm / km", fontsize=9)
    ax.legend(fontsize=7)
    ax = axes[2]
    ax.bar(x - 0.2, sel["lead_median_s"], 0.4, color=[colors[m] for m in order])
    ax2 = ax.twinx()
    ax2.plot(x + 0.2, sel["infer_ms"], "kD", ms=5)
    ax.set_xticks(x, order, rotation=20, fontsize=8)
    ax.set_ylabel("median lead time (s, bars)")
    ax2.set_ylabel("inference time (ms, diamonds)")
    ax.set_title("Lead time and compute cost (validation)", fontsize=9)
    fig.suptitle(f"NWDAF predictor selection: {win} selected (chosen on validation, never on test)", fontsize=10)
    fig.tight_layout()
    fig_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_dir / "fig_model_selection.png", dpi=150)
    plt.close(fig)
    print(f"figure : {fig_dir / 'fig_model_selection.png'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--model", help="force un modèle (sinon predictor.model de la configuration)")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    pc = cfg["predictor"]
    H, W = float(pc["horizon_s"]), float(cfg["notice"]["max_lookback_s"])
    seed = int(cfg["project"]["seed"])

    df = pd.read_parquet(P["samples"]).reset_index(drop=True)
    events = pd.read_parquet(P["events"])
    X = pr.make_features(df)
    y = pr.make_labels(df, events, H)
    usable = ~df["in_event"].to_numpy()
    train = usable & (df["split"] == "train").to_numpy()
    test = usable & (df["split"] == "test").to_numpy()
    if test.sum() == 0:
        print("ATTENTION : aucun passage de test ; l'évaluation se fait sur l'entraînement (optimiste)")
        test = train
    if y[train].sum() == 0 or y[train].sum() == train.sum():
        raise SystemExit("les données d'entraînement ne contiennent qu'une seule classe : "
                         "vérifiez l'exigence (requirement) et la quantité de traces")

    choice = a.model or str(pc.get("model", "auto"))
    sel = pd.DataFrame()
    if choice == "auto":
        print("Choix du modèle sur les passages de validation (jamais sur le test) :")
        choice, sel = select_model(cfg, df, X, y, events, train, seed)
        if not sel.empty:
            sel.to_csv(ensure_parent(P["pred_alarms"].parent / "model_selection.csv"), index=False)
            sel.to_csv(ensure_parent(P["tables_dir"] / "model_selection.csv"), index=False)
        print(f"-> modèle retenu : {choice}")
        if not sel.empty:
            sel = test_all(cfg, df, X, y, events, train, test, seed, sel)
            sel.to_csv(ensure_parent(P["pred_alarms"].parent / "model_selection.csv"), index=False)
            sel.to_csv(ensure_parent(P["tables_dir"] / "model_selection.csv"), index=False)
            plot_selection(sel, P["fig_dir"], cfg)
    try:
        model, kind = pr.new_model(seed, choice)
    except ImportError:
        print(f"ATTENTION : {choice} non installé ; HistGradientBoosting (scikit-learn) à la place")
        model, kind = pr.new_model(seed, "hgb")
    fit(model, kind, X[train], y[train])
    theta_star = None
    if not sel.empty and (sel["model"] == kind).any():
        theta_star = sel.loc[sel["model"] == kind, "theta_at_budget"].iloc[0]
    with open(ensure_parent(P["pred_model"]), "wb") as f:
        pickle.dump({"model": model, "columns": list(X.columns), "kind": kind, "horizon_s": H,
                     "theta_at_budget": theta_star}, f)
    score = np.full(len(df), np.nan)
    score[test] = model.predict_proba(X[test])[:, 1]
    metrics = {"model": kind, "selection": "auto" if not sel.empty else "fixe", "horizon_s": H,
               "n_train": int(train.sum()), "n_test": int(test.sum()), "pos_rate_train": float(y[train].mean()),
               "theta_at_budget_validation": theta_star}
    try:
        from sklearn.metrics import average_precision_score, roc_auc_score

        metrics["auc_test"] = float(roc_auc_score(y[test], score[test]))
        metrics["pr_auc_test"] = float(average_precision_score(y[test], score[test]))
    except ValueError:
        metrics["auc_test"] = None

    test_runs = df.loc[test, "run_id"].unique()
    ev_test = events[events["run_id"].isin(test_runs)]
    km = sum(path_km(g) for _, g in df[df["run_id"].isin(test_runs)].groupby("run_id"))
    alarm_rows, fa_rows = [], []
    eval_thetas = {round(float(t), 2) for t in pc["thresholds"]}
    if theta_star is not None and pd.notna(theta_star):
        eval_thetas.add(round(float(theta_star), 2))
        print(f"seuil de fonctionnement θ* = {round(float(theta_star), 2)} (choisi en validation, utilisé par le NWDAF et SUMO)")
    eval_thetas = sorted(eval_thetas)
    for theta in eval_thetas:
        n_fa = 0
        for rid, g in df[test].groupby("run_id"):
            starts = pr.alarm_starts(g["t"].to_numpy(), score[g.index.to_numpy()], float(theta),
                                     float(pc["refractory_s"]))
            evr = ev_test[ev_test["run_id"] == rid].sort_values("t_d")
            wins = [(float(d_) - W, float(e_)) for d_, e_ in zip(evr["t_d"], evr["t_end"])]
            n_fa += sum(1 for ta in starts if not any(w0 <= ta <= w1 for w0, w1 in wins))
            prev_end = -np.inf
            for _, e in evr.iterrows():
                lo, prev_end = max(float(e["t_d"]) - W, prev_end), max(prev_end, float(e["t_end"]))
                cand = starts[(starts >= lo) & (starts < e["t_d"])]
                alarm_rows.append({"event_id": int(e["event_id"]), "theta": float(theta),
                                   "notice_raw_s": float(e["t_d"] - cand.min()) if len(cand) else np.nan})
        fa_rows.append({"theta": float(theta), "n_false": n_fa, "km": km, "per_km": n_fa / km if km > 0 else np.nan})
    al = pd.DataFrame(alarm_rows)
    fa = pd.DataFrame(fa_rows)
    al.to_csv(ensure_parent(P["pred_alarms"]), index=False)
    fa.to_csv(P["pred_fa"], index=False)
    write_json(P["pred_metrics"], metrics)
    print(f"modèle {kind}, AUC test = {metrics['auc_test']}, PR-AUC test = {metrics.get('pr_auc_test')}")
    for theta in eval_thetas:
        sub = al[al["theta"] == float(theta)]
        rec = float(sub["notice_raw_s"].notna().mean()) if len(sub) else float("nan")
        med = sub["notice_raw_s"].median()
        print(f"   θ={theta}: alertes avant {rec:.0%} des dégradations, préavis brut médian {med:.1f} s, "
              f"fausses alertes {fa.loc[fa['theta'] == float(theta), 'per_km'].iloc[0]:.2f} / km")


if __name__ == "__main__":
    main()
