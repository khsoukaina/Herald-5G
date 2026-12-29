#!/usr/bin/env python3
"""70 : vérifie le scénario de bout en bout, maillon par maillon, à partir des fichiers produits.

traces -> 5 modèles -> modèle retenu + θ* -> NWDAF du banc (même modèle, même θ*) -> alertes par le
vrai NEF jusqu'à l'AF -> préavis mesuré -> préavis composé -> vitesses -> SUMO -> benchmark -> figures.

Statuts : OK (maillon vérifié), À VOIR (présent mais suspect), MANQUE (maillon absent : la chaîne est cassée).
Sortie : results/tables/e2e_check.csv ; code de sortie 1 s'il manque un maillon.
"""
import argparse
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from herald.config import ensure_parent, load_config, paths  # noqa: E402
from herald.predictor import operating_theta  # noqa: E402

ROWS = []


def check(step, status, detail):
    ROWS.append({"étape": step, "statut": status, "détail": detail})
    mark = {"OK": "  OK   ", "À VOIR": "À VOIR ", "MANQUE": "MANQUE "}[status]
    print(f"[{mark}] {step:<34} {detail}")


def read_jsonl(p):
    out = []
    if Path(p).exists():
        for line in open(p, encoding="utf-8"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    T = P["tables_dir"]
    pc = cfg["predictor"]

    # --- 1. traces -------------------------------------------------------------------
    if P["samples"].exists() and P["events"].exists():
        s, e = pd.read_parquet(P["samples"]), pd.read_parquet(P["events"])
        check("1. traces", "OK", f"{s['run_id'].nunique()} passages, {len(e)} dégradations")
    else:
        check("1. traces", "MANQUE", "lancez 21_prepare_traces.py")

    # --- 2. comparaison des modèles ----------------------------------------------------
    sel_p = T / "model_selection.csv"
    kind, theta_star = None, None
    if sel_p.exists():
        sel = pd.read_csv(sel_p)
        want = list(pc.get("candidates", []))
        got = list(sel["model"])
        miss = [m for m in want if m not in got]
        win = sel.loc[sel["selected"].astype(str) == "True"]
        if len(win) != 1:
            check("2. comparaison des modèles", "MANQUE", "aucun modèle marqué selected = True")
        else:
            w = win.iloc[0]
            kind, theta_star = str(w["model"]), float(w["theta_at_budget"])
            ok_inf = float(w["infer_ms"]) <= float(pc.get("max_infer_ms", 50))
            nve = int(w["val_events"]) if "val_events" in w and pd.notna(w["val_events"]) else -1
            if 0 <= nve < int(pc.get("min_validation_events", 20)):
                check("2a. taille de la validation", "À VOIR",
                      f"{nve} dégradation(s) en validation : choix du modèle non fiable, il faut plus de passages")
            check("2. comparaison des modèles", "OK" if not miss and ok_inf else "À VOIR",
                  f"{len(got)} modèles ({', '.join(got)}) ; retenu {kind}, θ*={theta_star:g}, "
                  f"prévenues {w['recall_at_budget']:.0%} (val) / {w['recall_test']:.0%} (test), "
                  f"inférence {w['infer_ms']:.1f} ms" + (f" ; NON ÉVALUÉS : {', '.join(miss)}" if miss else ""))
            close = sel[(sel["model"] != kind) & (sel["recall_at_budget"] >= w["recall_at_budget"] - 1e-9)]
            if not close.empty:
                check("2b. égalité au critère principal", "À VOIR",
                      f"{', '.join(close['model'])} à égalité de rappel : départagé par la PR-AUC (règle fixée "
                      "avant le test) ; à dire dans le papier")
    else:
        check("2. comparaison des modèles", "MANQUE", "lancez 22_train_predictor.py")

    # --- 3. modèle sauvegardé = modèle retenu, θ* cohérent ----------------------------------
    if P["pred_model"].exists():
        with open(P["pred_model"], "rb") as f:
            m = pickle.load(f)
        th_run = operating_theta(cfg["nwdaf"]["theta"], P)
        same = kind is None or m.get("kind") == kind
        same_th = theta_star is None or abs(th_run - theta_star) < 1e-6
        check("3. model.pkl chargé par le NWDAF", "OK" if same and same_th else "À VOIR",
              f"{m.get('kind')}, θ utilisé = {th_run:g}" + ("" if same_th else f" ≠ θ* = {theta_star:g} (nwdaf.theta : mettez auto)"))
    else:
        check("3. model.pkl chargé par le NWDAF", "MANQUE", f"{P['pred_model']} absent")

    # --- 4. banc : abonnements NEF ---------------------------------------------------------
    ch = P["channels"]
    if ch.exists():
        txt = ch.read_text()
        n_mon = txt.count("CORR_MON_")
        has_nw = "CORR_NWDAF=" in txt
        check("4. abonnements au vrai NEF", "OK" if n_mon and has_nw else "À VOIR",
              f"{n_mon} canal(aux) moniteur, canal NWDAF {'présent' if has_nw else 'ABSENT'}")
    else:
        check("4. abonnements au vrai NEF", "MANQUE", "bench/05_subscribe.sh n'a pas tourné")

    # --- 5. alerte native --------------------------------------------------------------------
    nat_p = T / "native_check.csv"
    if nat_p.exists():
        nc = pd.read_csv(nat_p)
        n, k = int(nc["essais"].sum()), int(nc["avec_notification_native"].sum())
        check("5. alerte native free5GC", "OK", f"{k}/{n} essais avec notification native (constat attendu : 0)")
    else:
        check("5. alerte native free5GC", "À VOIR", "contrôle natif non lancé (SKIP_NATIVE ?)")

    # --- 6. moniteur QoS (épisodes) ---------------------------------------------------------
    bn = T / "bench_notice.csv"
    check("6. moniteur QoS -> NEF -> AF", "OK" if bn.exists() else "À VOIR",
          "bench_notice.csv présent" if bn.exists() else "pas d'épisodes (SKIP_CAMPAIGN ?)")

    # --- 7. NWDAF : alertes émises et livrées par le NEF -------------------------------------
    nw = pd.DataFrame(read_jsonl(P["nwdaf_log"]))
    if nw.empty:
        check("7. NWDAF -> NEF -> AF", "MANQUE", "aucune alerte NWDAF (data/bench/nwdaf.out)")
    else:
        codes = nw.get("http_code", pd.Series(dtype=object))
        ok = codes.map(lambda c: isinstance(c, (int, float)) and 200 <= c < 300).mean()
        th_log = sorted(set(np.round(nw["theta"].dropna().astype(float), 2))) if "theta" in nw else []
        via = sorted(set(nw.get("deliver", pd.Series(["?"])).astype(str)))
        check("7. NWDAF -> NEF -> AF", "OK" if ok > 0.95 else "À VOIR",
              f"{len(nw)} alertes, {ok:.0%} acceptées par le NEF, livraison {via}, θ du journal {th_log}")

    # --- 8. préavis livré sur le banc (rejeu) -------------------------------------------------
    rp_p = T / "bench_replay_notice.csv"
    if rp_p.exists():
        rp = pd.read_csv(rp_p)
        for _, r in rp.iterrows():
            med = "—" if pd.isna(r["median"]) else f"{r['median']:+.2f} s"
            st = "OK" if r["source"] != "predictive_bench" or (r["positive"] > 0.5) else "À VOIR"
            check(f"8. préavis banc : {r['source']}@{r['param']:g}", st,
                  f"{int(r['n'])} dégradations, prévenues {r['warned']:.0%}, médiane {med}, positives {r['positive']:.0%}")
    else:
        check("8. préavis livré sur le banc", "MANQUE", "pas de rejeu (11_replay_trace.py)")

    # --- 9. délai NWDAF -> AF mesuré (utilisé par 30) -------------------------------------------
    if P["sbi_pairs"].exists():
        sp = pd.read_csv(P["sbi_pairs"])
        h = sp[(sp["proto"] == "af-log") & (sp["src_name"] == "NWDAF")]["latency_ms"]
        q = sp[(sp["proto"] == "af-log") & (sp["src_name"] == "QOSMON")]["latency_ms"]
        check("9. maillons mesurés (journaux)", "OK" if len(h) else "À VOIR",
              f"NWDAF→AF médiane {h.median():.1f} ms (n={len(h)}) ; moniteur→AF médiane {q.median():.1f} ms (n={len(q)})"
              if len(h) else "pas de délai NWDAF→AF : 30 utilisera les valeurs de repli")
    else:
        check("9. maillons mesurés (journaux)", "MANQUE", "sbi_pairs.csv absent (13, 14)")

    # --- 10. préavis composé au θ* ----------------------------------------------------------
    if P["notice"].exists():
        n = pd.read_parquet(P["notice"])
        th = operating_theta(cfg["herald"]["predictive_theta"], P)
        pred = n[(n["source"] == "predictive") & np.isclose(n["param"], th)]
        fb = (pred["provenance"] == "fallback").mean() if len(pred) else 1.0
        check("10. préavis composé (30)", "OK" if len(pred) and fb == 0 else "À VOIR",
              f"prédictive@{th:g} : {len(pred)} dégradations, prévenues {(pred['notice_s'] > -1e8).mean():.0%}, "
              f"médiane des prévenues {pred.loc[pred['notice_s'] > -1e8, 'notice_s'].median():+.1f} s, "
              f"{'délais du banc' if fb == 0 else 'délais de REPLI'}" if len(pred) else f"pas de prédictive@{th:g} : relancez 22 puis 30")
    else:
        check("10. préavis composé (30)", "MANQUE", "lancez 30_compose_notice.py")

    # --- 11. vitesses ------------------------------------------------------------------------
    sp_files = list(P["speed_dir"].glob("*.csv")) if P["speed_dir"].exists() else []
    check("11. tables de vitesse (31)", "OK" if sp_files else "MANQUE", f"{len(sp_files)} table(s)")

    # --- 12. benchmark SUMO ----------------------------------------------------------------
    bm_p = T / "benchmark.csv"
    if bm_p.exists():
        bm = pd.read_csv(bm_p).set_index("policy")
        want = list(cfg["benchmark"]["policies"])
        miss = [p for p in want if p not in bm.index]
        check("12. benchmark SUMO (60)", "OK" if not miss else "À VOIR",
              f"{len(bm)} politiques, graines {int(bm['n'].min())}–{int(bm['n'].max())}" + (f" ; ABSENTES : {miss}" if miss else ""))
        if "B3_herald" in bm.index:
            b3 = bm.loc["B3_herald"]
            for ref in ("S0_aucune_alerte", "B0_full", "B2_latency"):
                if ref in bm.index:
                    r = bm.loc[ref]
                    better = b3["exposure_pct"] <= r["exposure_pct"] and b3["unsafe_per_100km"] <= r["unsafe_per_100km"]
                    lap = 100 * (b3["mean_lap_s"] - r["mean_lap_s"]) / r["mean_lap_s"]
                    slow = lap > 25
                    check(f"12b. HERALD vs {ref}", "OK" if better and not slow else "À VOIR",
                          f"exposition {b3['exposure_pct']:.2f} % vs {r['exposure_pct']:.2f} % ; dangereuses/100 km "
                          f"{b3['unsafe_per_100km']:.2f} vs {r['unsafe_per_100km']:.2f} ; tour {lap:+.1f} %"
                          + (" ; TROP LENT : le gain vient du ralentissement, voir 62" if slow else ""))
    else:
        check("12. benchmark SUMO (60)", "MANQUE", "lancez 60_benchmark.py")

    # --- 12c. efficacité égale (62) ---------------------------------------------------------
    iso_p = T / "iso_efficiency.csv"
    if iso_p.exists():
        iso = pd.read_csv(iso_p)
        for b, g in iso.groupby("budget_pct"):
            h = g[(g["policy"] == "B3_herald") & (g["in_budget"].astype(str) == "True")]
            holds = g["conclusion_tient"].astype(str).eq("True").any()
            det = (f"HERALD ρ={h['param'].iloc[0]:g} : exposition {h['exposure_pct'].iloc[0]:.1f} %, "
                   f"tour {h['lap_overhead_pct'].iloc[0]:+.1f} %") if len(h) else "HERALD hors budget à tous les ρ"
            check(f"12c. efficacité égale (≤ B0+{b:g} %)", "OK" if holds else "À VOIR", det)
    else:
        check("12c. efficacité égale (62)", "MANQUE", "lancez 62_iso_efficiency.py")

    # --- 13. figures --------------------------------------------------------------------------
    want_f = ["fig_model_selection.png", "fig_notice_cdf.png", "fig_bench_replay.png", "fig_benchmark.png",
              "fig_frontier.png", "fig_speed_profile.png"]
    have = [f for f in want_f if (P["fig_dir"] / f).exists()]
    miss = [f for f in want_f if f not in have]
    check("13. figures", "OK" if not miss else "À VOIR", f"{len(have)}/{len(want_f)}" + (f" ; absentes : {', '.join(miss)}" if miss else ""))

    out = ensure_parent(T / "e2e_check.csv")
    pd.DataFrame(ROWS).to_csv(out, index=False)
    n_miss = sum(r["statut"] == "MANQUE" for r in ROWS)
    n_warn = sum(r["statut"] == "À VOIR" for r in ROWS)
    bad = [r for r in ROWS if r["statut"] != "OK"]
    if bad:
        print("\nÀ regarder :")
        for r in bad:
            print(f"   [{r['statut']}] {r['étape']} : {r['détail']}")
    print(f"\n{len(ROWS)} vérifications : {n_miss} maillon(s) manquant(s), {n_warn} à voir -> {out}")
    sys.exit(1 if n_miss else 0)


if __name__ == "__main__":
    main()
