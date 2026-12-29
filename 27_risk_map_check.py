#!/usr/bin/env python3
"""27 : la carte de risque tient-elle HORS ÉCHANTILLON, en LTE (Berlin) et en 5G NSA (DoNext H-Bahn) ?

Pourquoi : la boucle fermée sur DoNext n'est pas défendable (pings toutes les 16 s en médiane, 63 dégradations dans
les passages denses, contrôles de 21/22 non remplis). DoNext sert donc à vérifier en 5G NSA la PRÉMISSE du levier
principal de HERALD (−49 points sur Berlin, sans IA) : les dégradations reviennent aux mêmes endroits de la ligne.

Ce que fait le script (aucune simulation, aucun banc, rien d'écrasé) :
1. DoNext : garde les passages à pings denses (pas ≤ --max-ping-step, 8 s par défaut : début connu à ±6 s, environ
   un segment de 50 m), écrit data/donext/raw/donext_*_dense.csv et config/donext_dense.yaml (hérite de donext.yaml) ;
2. lance 21_prepare_traces.py sur ce sous-ensemble (mêmes règles que Berlin : exigence, segments, découpage) ;
3. pour chaque jeu : carte de risque apprise sur les passages d'ENTRAÎNEMENT (les plus anciens), jugée sur les
   passages de TEST (les plus récents) : AUC par visite de segment, part des dégradations de test tombant dans les
   20 % de ligne les plus risqués (hasard = 20 %), IC 95 % par bootstrap des passages (entraînement ET test).

  python 27_risk_map_check.py
Sortie : results/cross/tab_riskmap.csv et results/cross/paper/tab_riskmap.tex
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from herald.config import ensure_parent, load_config, paths  # noqa: E402


def ping_step(g: pd.DataFrame) -> float:
    """Pas moyen des pings d'un passage : un nouveau ping = une nouvelle valeur de RTT tenue (même règle que 26)."""
    r = g["rtt_ms"].to_numpy(float)
    ok = np.isfinite(r)
    new = ok & (~np.r_[False, ok[:-1]] | (r != np.r_[np.nan, r[:-1]]))
    n = int(new.sum())
    return len(g) / n if n else np.inf


def make_dense(max_step: float) -> Path:
    cfg = load_config(str(ROOT / "config" / "donext.yaml"))
    out_files, n_all, n_keep = [], 0, 0
    for f in cfg["traces"]["files"]:
        src = ROOT / f
        d = pd.read_csv(src)
        st = d.groupby("run_id", sort=False).apply(ping_step, include_groups=False)
        keep = set(st.index[st <= max_step])
        n_all += len(st)
        n_keep += len(keep)
        dst = src.with_name(src.stem + "_dense.csv")
        d[d["run_id"].isin(keep)].to_csv(dst, index=False)
        out_files.append(str(dst.relative_to(ROOT)))
    print(f"DoNext : {n_keep} passages sur {n_all} ont des pings toutes les {max_step:g} s au plus -> {', '.join(out_files)}")
    cf = ROOT / "config" / "donext_dense.yaml"
    cf.write_text(f"""# DoNext H-Bahn, passages à pings denses (pas ≤ {max_step:g} s) ; généré par 27_risk_map_check.py
# Tout le reste (exigence, segments, découpage dans le temps) est hérité de donext.yaml, donc de berlin.yaml.
extends: donext.yaml
project:
  data_dir: data/donext_dense
  results_dir: results/donext_dense
traces:
  files: {json.dumps(out_files)}
""", encoding="utf-8")
    return cf


def capture(p: np.ndarray, length: np.ndarray, deg: np.ndarray, q: float) -> float:
    """Part des dégradations dans les segments les plus risqués couvrant q de la longueur de ligne.
    Ex æquo à la frontière : comptés au prorata (espérance d'un départage au hasard)."""
    tot = deg.sum()
    if tot == 0:
        return np.nan
    budget = q * length.sum()
    got = 0.0
    for v in np.unique(p)[::-1]:
        m = p == v
        L = length[m].sum()
        if L <= budget:
            got += deg[m].sum()
            budget -= L
        else:
            got += deg[m].sum() * (budget / L if L > 0 else 0.0)
            break
    return got / tot


def auc(score: np.ndarray, y: np.ndarray) -> float:
    pos, neg = score[y == 1], score[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return np.nan
    from scipy.stats import rankdata
    r = rankdata(np.r_[pos, neg])                      # rangs moyens : les ex æquo comptent pour 1/2
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def evaluate(cfg_path: Path, q: float, n_boot: int, seed: int) -> dict:
    cfg = load_config(str(cfg_path))
    P = paths(cfg)
    runs = pd.read_csv(P["runs"], index_col=0)
    vis = pd.read_parquet(P["visits"])
    seg = pd.read_csv(P["segments"])
    ev = pd.read_parquet(P["events"])
    pers = json.loads(Path(P["persistence"]).read_text(encoding="utf-8"))
    smp = pd.read_parquet(P["samples"], columns=["run_id", "t", "rtt_ms"])
    n_seg = len(seg)
    length = seg["length"].to_numpy(float)
    vis = vis.assign(seg_id=vis["seg_id"].clip(0, n_seg - 1), y=vis["degraded"].astype(int),
                     split=vis["run_id"].map(runs["split"]))
    tr_runs = runs.index[runs["split"] == "train"].to_numpy()
    te_runs = runs.index[runs["split"] == "test"].to_numpy()
    by_run = {r: g for r, g in vis.groupby("run_id")}

    def stats(train_ids, test_ids):
        tr = pd.concat([by_run[r] for r in train_ids if r in by_run])
        te = pd.concat([by_run[r] for r in test_ids if r in by_run])
        nv = np.bincount(tr["seg_id"], minlength=n_seg).astype(float)
        nd = np.bincount(tr["seg_id"], weights=tr["y"], minlength=n_seg)
        p_glob = nd.sum() / max(nv.sum(), 1.0)
        p = np.where(nv > 0, nd / np.maximum(nv, 1.0), p_glob)
        d_te = np.bincount(te["seg_id"], weights=te["y"], minlength=n_seg)
        return auc(p[te["seg_id"].to_numpy()], te["y"].to_numpy()), capture(p, length, d_te, q)

    a0, c0 = stats(tr_runs, te_runs)
    rng = np.random.default_rng(seed)
    A, Cp = [], []
    for _ in range(n_boot):
        a, c = stats(rng.choice(tr_runs, len(tr_runs)), rng.choice(te_runs, len(te_runs)))
        A.append(a)
        Cp.append(c)
    A, Cp = np.asarray(A, float), np.asarray(Cp, float)
    # concentration dans l'échantillon (optimiste, pour référence) : carte apprise et jugée sur TOUS les passages
    d_all = np.bincount(vis["seg_id"], weights=vis["y"], minlength=n_seg)
    c_in = capture(seg["p_deg"].to_numpy(float), length, d_all, q)
    steps = smp.groupby("run_id", sort=False).apply(ping_step, include_groups=False)
    km = float(runs["length_m"].sum()) / 1000.0 if "length_m" in runs else np.nan
    return {"config": cfg_path.name, "passes_train": len(tr_runs), "passes_test": len(te_runs),
            "events_train": int((ev["split"] == "train").sum()), "events_test": int((ev["split"] == "test").sum()),
            "events_per_100km": 100 * len(ev) / km if km > 0 else np.nan,
            "onset_resolution_s": float(steps.replace(np.inf, np.nan).median()),
            "T_c_s": float(pers["T_c_s"]), "T_c_reliable": bool(pers["reliable"]),
            "auc": a0, "auc_lo": np.nanpercentile(A, 2.5), "auc_hi": np.nanpercentile(A, 97.5),
            "capture": c0, "capture_lo": np.nanpercentile(Cp, 2.5), "capture_hi": np.nanpercentile(Cp, 97.5),
            "capture_in_sample": c_in, "q": q}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-ping-step", type=float, default=8.0, help="DoNext : pas des pings maximal d'un passage (s)")
    ap.add_argument("--top", type=float, default=0.2, help="part de la ligne jugée la plus risquée")
    ap.add_argument("--boot", type=int, default=2000)
    ap.add_argument("--skip-donext", action="store_true", help="ne refait ni le sous-ensemble ni 21 (déjà faits)")
    a = ap.parse_args()

    if not a.skip_donext:
        cf = make_dense(a.max_ping_step)
        print("\n21 sur le sous-ensemble DoNext dense (mêmes règles que Berlin) :")
        env = dict(os.environ, HERALD_CONFIG=str(cf), PYTHONUNBUFFERED="1")
        r = subprocess.run([sys.executable, str(ROOT / "21_prepare_traces.py"), "--config", str(cf)], cwd=ROOT, env=env)
        if r.returncode != 0:
            sys.exit("ARRÊT : 21 a échoué sur le sous-ensemble DoNext dense (voir le message ci-dessus)")

    seed = int(load_config(str(ROOT / "config" / "berlin.yaml"))["project"]["seed"])
    rows = []
    for name, rat in (("berlin.yaml", "LTE"), ("donext_dense.yaml", "5G NSA")):
        r = evaluate(ROOT / "config" / name, a.top, a.boot, seed)
        r["dataset"], r["rat"] = ("Berlin V2X" if name.startswith("berlin") else "DoNext H-Bahn"), rat
        rows.append(r)
    T = pd.DataFrame(rows)
    out = ensure_parent(ROOT / "results" / "cross" / "tab_riskmap.csv")
    T.to_csv(out, index=False)

    print(f"\ncarte de risque apprise sur les passages d'entraînement (anciens), jugée sur les passages de test (récents) ; "
          f"IC 95 % par bootstrap des passages ; {100 * a.top:.0f} % de ligne les plus risqués (hasard = {100 * a.top:.0f} %)")
    for _, r in T.iterrows():
        print(f"\n{r['dataset']} ({r['rat']}) : {r['passes_train']} passages d'entraînement / {r['passes_test']} de test ; "
              f"dégradations {r['events_train']} / {r['events_test']} ; {r['events_per_100km']:.0f} pour 100 km ; "
              f"début connu à ±{r['onset_resolution_s']:.0f} s ; T_c = {r['T_c_s']:.0f} s"
              f"{'' if r['T_c_reliable'] else ' (NON fiable)'}")
        print(f"   AUC par visite de segment : {r['auc']:.2f} [{r['auc_lo']:.2f} ; {r['auc_hi']:.2f}]   (0,5 = aucune mémoire du lieu)")
        print(f"   dégradations de test dans les {100 * a.top:.0f} % de ligne les plus risqués : {r['capture']:.0%} "
              f"[{r['capture_lo']:.0%} ; {r['capture_hi']:.0%}]   (dans l'échantillon : {r['capture_in_sample']:.0%})")
        held = r["auc_lo"] > 0.5 and r["capture_lo"] > a.top
        print(f"   -> {'la carte de risque TIENT hors échantillon' if held else 'NON démontré hors échantillon (IC trop large ou effet absent)'}")

    tex = ensure_parent(ROOT / "results" / "cross" / "paper" / "tab_riskmap.tex")
    lines = [r"\begin{tabular}{lcccc}", r"\toprule",
             r"Dataset & passes (train/test) & degradations (train/test) & AUC [95\% CI] & "
             rf"test degradations in top {100 * a.top:.0f}\,\% [95\% CI] \\", r"\midrule"]
    for _, r in T.iterrows():
        lines.append(f"{r['dataset']} ({r['rat']}) & {r['passes_train']}/{r['passes_test']} & "
                     f"{r['events_train']}/{r['events_test']} & {r['auc']:.2f} [{r['auc_lo']:.2f}, {r['auc_hi']:.2f}] & "
                     f"{100 * r['capture']:.0f}\\,\\% [{100 * r['capture_lo']:.0f}, {100 * r['capture_hi']:.0f}] \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    tex.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\ntableau : {out}\nLaTeX : {tex}")


if __name__ == "__main__":
    main()
