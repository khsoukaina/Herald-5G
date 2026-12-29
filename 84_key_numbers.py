#!/usr/bin/env python3
"""Étape 84 : dossier FINAL du papier. Rassemble figures, tableaux LaTeX et chiffres clés en un seul endroit.
Ne calcule rien de nouveau : il lit les sorties déjà produites (62, 63, 67, 68, 14, 27, 28, 81, 83, 80).

  python 84_key_numbers.py --config config/berlin.yaml
Sortie : results/<jeu>/paper_final/
   figures/        tous les PDF et PNG du papier (copiés de figures/paper)
   tables/         tous les .tex (tables/paper et results/cross/paper)
   key_numbers.md  les chiffres à citer, avec leur fichier source
   MANIFEST.md     liste des fichiers, ce que chacun montre, et ce qui manque
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from herald.config import load_config, paths  # noqa: E402

FIGS = {"fig1_notice_cdf": "notice delivered by each alert path, measured on free5GC (trace replay)",
        "fig2_chain_latency": "monitor -> NEF -> AF delay vs NEF background load",
        "fig3_predictor": "five models: degradations warned >= minimum notice (validation, test)",
        "fig4_scenarios": "SUMO scenarios: exposure and lap time",
        "fig5_iso": "safety at equal lap time: standard NEF, latency rule, NEF + AI, HERALD",
        "fig6_spacetime": "space-time trajectories",
        "fig7_ablation": "ablation: HERALD without AI, uniform budget",
        "fig8_notice_sensitivity": "how good the NWDAF must be before notice promises pay off"}
TABS = {"tab_scenarios": "SUMO scenarios", "tab_predictor": "model comparison", "tab_notice": "notice per alert path",
        "tab_robustness": "robustness", "tab_ablation": "ablation at equal lap time",
        "tab_ablation_paired": "paired ablation (per seed)", "tab_3gpp": "3GPP conformance of the testbed",
        "tab_riskmap": "risk map out of sample, Berlin (LTE) and DoNext (5G NSA)"}


def block(title, df, src, note=""):
    s = [f"## {title}", f"source : `{src}`" + (f" ; {note}" if note else ""), "", "```",
         df.to_string(index=False, float_format=lambda v: f"{v:.3g}"), "```", ""]
    return "\n".join(s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    res, tabd = Path(P["results"]), Path(P["tables_dir"])
    out = res / "paper_final"
    if out.exists():
        shutil.rmtree(out)
    (out / "figures").mkdir(parents=True)
    (out / "tables").mkdir(parents=True)
    md, missing = [f"# Chiffres clés ({cfg['project'].get('name', res.name)})", ""], []

    def rel(p):
        try:
            return str(Path(p).relative_to(ROOT))
        except ValueError:
            return str(p)

    # 1. efficacité égale (62)
    f = tabd / "iso_efficiency.csv"
    if f.exists():
        d = pd.read_csv(f)
        keep = [c for c in ("budget_pct", "policy", "in_budget", "param", "exposure_pct", "unsafe_per_100km",
                            "lap_overhead_pct") if c in d]
        md.append(block("Sécurité à temps de tour égal (62)", d[keep], rel(f),
                        "exposure_pct = dégradations abordées trop vite ; param = ρ (HERALD) ou latence de référence (B2)"))
    else:
        missing.append(rel(f))
    rho_f = tabd / "rho_operating.txt"
    if rho_f.exists():
        md.append(f"ρ de fonctionnement (62) : **{rho_f.read_text().strip()}**\n")

    # 2. ablation appariée (83)
    f = tabd / "ablation_paired.csv"
    if f.exists():
        d = pd.read_csv(f)
        rhos = None
        it = tabd / "iso_efficiency.csv"
        if it.exists():
            b = pd.read_csv(it)
            b = b[(b["policy"] == "B6_herald_ia") & (b["in_budget"].astype(str).str.lower() == "true")]
            rhos = sorted(set(b["param"].dropna().astype(float)))
        if rhos:
            d = d[d["rho"].isin(rhos)]
        keep = ["rho", "what", "exp_a_pct", "exp_b_pct", "d_exp_pts", "d_exp_lo", "d_exp_hi", "p_paired_t",
                "seeds_lower", "n_seeds", "d_lap_pct_of_B0"]
        md.append(block("Ablation appariée par graine (83), aux ρ des trois budgets", d[[c for c in keep if c in d]],
                        rel(f), "d_exp_pts < 0 : la première politique expose moins"))
    else:
        missing.append(rel(f))

    # 3. carte de risque hors échantillon (27)
    f = ROOT / "results" / "cross" / "tab_riskmap.csv"
    if f.exists():
        d = pd.read_csv(f)
        keep = ["dataset", "rat", "passes_train", "passes_test", "events_train", "events_test", "onset_resolution_s",
                "auc", "auc_lo", "auc_hi", "capture", "capture_lo", "capture_hi", "capture_in_sample"]
        md.append(block("Carte de risque hors échantillon (27)", d[[c for c in keep if c in d]], rel(f),
                        "capture = part des dégradations de test dans les 20 % de ligne les plus risqués (hasard 0,2)"))
    else:
        missing.append(rel(f))

    # 4. sensibilité à la qualité de l'IA (28)
    f = tabd / "notice_sensitivity.csv"
    if f.exists():
        d = pd.read_csv(f)
        rows = []
        for rho, g in d.groupby("rho", sort=False):
            cur = g[g["is_current"].astype(str).str.lower() == "true"]
            hit = g[g["time_saving_pct"] >= 1.0]
            at = {x: g.loc[np.isclose(g["recall_at_min_lead"], x), "time_saving_pct"] for x in (0.5, 0.8)}
            rows.append({"rho": rho, "budget_pct": g["budget_pct"].iloc[0],
                         "recall_now": float(cur["recall_at_min_lead"].iloc[0]) if len(cur) else np.nan,
                         "saving_now_pct": float(cur["time_saving_pct"].iloc[0]) if len(cur) else np.nan,
                         "recall_for_1pct_saving": float(hit["recall_at_min_lead"].iloc[0]) if len(hit) else np.nan,
                         "saving_at_50pct": float(at[0.5].iloc[0]) if len(at[0.5]) else np.nan,
                         "saving_at_80pct": float(at[0.8].iloc[0]) if len(at[0.8]) else np.nan})
        md.append(block("Qualité de l'IA nécessaire pour que les promesses de préavis servent (28)", pd.DataFrame(rows),
                        rel(f), "gain de temps de parcours PRÉVU par la table, à budget de risque égal, contre HERALD sans IA"))
    else:
        missing.append(rel(f))

    # 5. tableaux déjà calculés, recopiés tels quels
    for title, pat in (("Incertitudes (68)", "uncertainty.csv"), ("Scénarios SUMO (63)", "bench3_*.csv"),
                       ("Moniteur (67)", "monitor_check_*.csv"), ("Banc : préavis du rejeu (14)", "bench_replay_notice.csv"),
                       ("Banc : préavis par cause (14)", "bench_replay_notice_by_cause.csv"),
                       ("Banc : mise en place des abonnements (14)", "subscription_setup.csv"),
                       ("Banc : alerte native (14)", "native_check.csv"), ("Choix du modèle (22)", "model_selection.csv")):
        fs = sorted(tabd.glob(pat))
        if not fs:
            missing.append(rel(tabd / pat))
        for f in fs:
            md.append(block(f"{title} : {f.stem}", pd.read_csv(f), rel(f)))

    # 6. DoNext (25, 27)
    f = ROOT / "data" / "donext" / "raw" / "donext_summary.json"
    if f.exists():
        s = json.loads(f.read_text(encoding="utf-8"))
        md += ["## DoNext H-Bahn (25)", f"source : `{rel(f)}`", "", "```",
               json.dumps({k: s[k] for k in ("subset", "ping_step_s", "rtt_hold_s", "route_m", "share_5g", "files")
                           if k in s}, indent=1, ensure_ascii=False), "```", ""]
    md += ["Détection de la 5G NSA (sortie de `25_donext.py convert`, non enregistrée dans un fichier) : sur les "
           "secondes étiquetées par la colonne network, SS-RSRP présent 97 % du temps quand l'étiquette dit 5G, "
           "0 % quand elle dit 4G (14 410 secondes).", ""]

    # 7. copies : figures et .tex
    figs = sorted((Path(P["fig_dir"]) / "paper").glob("*.pdf")) + sorted((Path(P["fig_dir"]) / "paper").glob("*.png"))
    for f in figs:
        shutil.copy2(f, out / "figures" / f.name)
    texs = sorted((tabd / "paper").glob("*.tex")) + sorted((ROOT / "results" / "cross" / "paper").glob("*.tex"))
    for f in texs:
        shutil.copy2(f, out / "tables" / f.name)
    for f in sorted((tabd / "paper").glob("*.md")):
        shutil.copy2(f, out / "tables" / f.name)

    man = ["# Dossier final du papier", "", "## Figures (PDF pour LaTeX, PNG 300 dpi)", ""]
    have_f = {f.stem for f in figs}
    for k, v in FIGS.items():
        man.append(f"- {'OK' if k in have_f else 'MANQUE'} `{k}` : {v}")
    for k in sorted(have_f - set(FIGS)):
        man.append(f"- OK `{k}`")
    man += ["", "## Tableaux LaTeX", ""]
    have_t = {f.stem for f in texs}
    for k, v in TABS.items():
        man.append(f"- {'OK' if k in have_t else 'MANQUE'} `{k}.tex` : {v}")
    for k in sorted(have_t - set(TABS)):
        man.append(f"- OK `{k}.tex`")
    if missing:
        man += ["", "## Sorties introuvables (étape non lancée ?)", ""] + [f"- `{m}`" for m in missing]
    (out / "MANIFEST.md").write_text("\n".join(man) + "\n", encoding="utf-8")
    (out / "key_numbers.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    n_miss = sum(1 for k in FIGS if k not in have_f) + sum(1 for k in TABS if k not in have_t)
    print(f"dossier final : {out}")
    print(f"   {len(figs)} fichiers de figures, {len(texs)} tableaux LaTeX ; "
          f"{n_miss} figure(s) ou tableau(x) attendus absents ; {len(missing)} sortie(s) introuvable(s)")
    print(f"   chiffres clés : {out / 'key_numbers.md'}\n   liste : {out / 'MANIFEST.md'}")
    for m in missing:
        print(f"   introuvable : {m}")


if __name__ == "__main__":
    main()
