#!/usr/bin/env python3
"""61 : sensibilité aux valeurs CHOISIES (non normalisées). Une valeur change à la fois, tout le reste
est gardé ; on relance seulement les étapes en aval, puis la comparaison À EFFICACITÉ ÉGALE (62), et on
regarde si la conclusion tient : à temps de tour égal (budget iso.sensitivity_budget_pct), HERALD (B3) aborde
moins de dégradations trop vite que le NEF standard (B0) et que la règle de latence (B2).

Les mesures du banc free5GC ne sont PAS refaites : chaque variante réutilise data/bench (délais mesurés).
À lancer APRÈS le banc (la charge CPU de SUMO fausserait les délais mesurés sur le banc).

   python 61_sensitivity.py --dry-run              plan : variantes et étapes relancées, sans rien lancer
   python 61_sensitivity.py --seeds 1 2 3          toutes les variantes
   python 61_sensitivity.py --only tp_1 ae_3       quelques variantes
   HERALD_CONFIG=config/demo.yaml python 61_sensitivity.py --seeds 1 2   sur la trace synthétique

Sorties : results/tables/sensitivity.csv, results/figures/fig_sensitivity.png,
une configuration et des résultats par variante (config/sens/, data/sens/, results/sens/).
"""
import argparse
import copy
import os
import subprocess
import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
import yaml  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from herald.config import ROOT, ensure_parent, get, load_config, paths  # noqa: E402
from herald.predictor import min_lead_s  # noqa: E402

# (nom, clé, valeur, raison) : une valeur change à la fois
VARIANTS = [
    ("base", None, None, "mêmes graines que les variantes"),
    ("ul_8", "requirement.ul_mbps", 8, "une seule caméra au lieu de quatre"),
    ("ul_16", "requirement.ul_mbps", 16, "deux caméras"),
    ("fa_0.5", "predictor.fa_budget_per_km", 0.5, "moins de fausses alertes tolérées"),
    ("fa_2", "predictor.fa_budget_per_km", 2.0, "plus de fausses alertes tolérées"),
    ("horizon_5", "predictor.horizon_s", 5, "prédiction à 5 s"),
    ("horizon_20", "predictor.horizon_s", 20, "prédiction à 20 s"),
    ("minlead_2", "predictor.min_lead_s", 2.0, "ancien préavis minimal fixé à 2 s"),
    ("tp_0.2", "shuttle.t_p", 0.2, "réaction rapide"),
    ("tp_1", "shuttle.t_p", 1.0, "réaction lente"),
    ("ac_2.5", "shuttle.a_c", 2.5, "freinage confortable plus fort"),
    ("ae_3", "shuttle.a_e", 3.0, "arrêt d'urgence plus doux"),
    ("ae_5", "shuttle.a_e", 5.0, "arrêt d'urgence plus fort"),
    ("vmax_4.4", "shuttle.v_max", 4.4, "16 km/h, vitesse typique d'exploitation"),
    ("relay_0.5", "fleet.relay_delay_s", 0.5, "relais de flotte rapide"),
    ("relay_2", "fleet.relay_delay_s", 2.0, "relais de flotte lent"),
]

# étapes relancées selon la première étape touchée
STEPS = [("21_prepare_traces.py", "traces"), ("22_train_predictor.py", "predictor"),
         ("30_compose_notice.py", "notice"), ("31_speed_tables.py", "speed"),
         ("40_build_sumo_line.py", "sumo"), ("62_iso_efficiency.py", None)]
FIRST = {"requirement": 0, "traces": 0, "predictor": 1, "notice": 2, "shuttle": 3, "fleet": 3, "herald": 3, "sim": 3}


def first_step(base_cfg, key):
    if key is None:
        return 3
    sec = key.split(".")[0]
    i = FIRST.get(sec, 0)
    # le préavis minimal « auto » dépend de la navette : le choix du modèle change aussi
    if sec == "shuttle" and key.split(".")[1] in ("t_p", "a_c", "v_max", "v0") \
            and base_cfg["predictor"].get("min_lead_s", "auto") in (None, "auto"):
        i = min(i, 1)
    return i


def nested(key, value):
    out = cur = {}
    parts = key.split(".")
    for p in parts[:-1]:
        cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value
    return out


def link(src, dst):
    if dst.is_symlink() or dst.exists():
        return
    if src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(src.resolve(), dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--seeds", type=int, nargs="*", help="graines du benchmark (défaut : benchmark.seeds)")
    ap.add_argument("--jobs", type=int)
    ap.add_argument("--only", nargs="*", help="noms des variantes à lancer")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    base_cfg = load_config(a.config)
    base_path = Path(base_cfg["_path"])
    BP = paths(base_cfg)
    if not BP["sbi_pairs"].exists():
        print(f"ATTENTION : pas de mesures du banc ({BP['sbi_pairs']}) : les délais seront ceux de repli")
    sens_cfg_dir = ROOT / "config" / "sens" / base_path.stem
    seeds = a.seeds or base_cfg.get("iso", {}).get("seeds", [1, 2])
    budget = float(base_cfg.get("iso", {}).get("sensitivity_budget_pct", 25))
    todo = [v for v in VARIANTS if not a.only or v[0] in a.only or v[0] == "base"]

    rows = []
    for name, key, value, why in todo:
        if key is not None and get(base_cfg, key) == value:
            print(f"-- {name} : identique à la référence ({key} = {value}), ignorée")
            continue
        i0 = first_step(base_cfg, key)
        steps = [s for s, _ in STEPS[i0:]]
        vdata = BP["data"] / "sens" / name
        vres = BP["results"] / "sens" / name
        over = {"extends": os.path.relpath(base_path, sens_cfg_dir),
                "project": {"data_dir": str(vdata.relative_to(ROOT)), "results_dir": str(vres.relative_to(ROOT))}}
        vcfg = copy.deepcopy(base_cfg)
        if key is not None:
            over.update(nested(key, value))
            cur = vcfg
            for p in key.split(".")[:-1]:
                cur = cur[p]
            cur[key.split(".")[-1]] = value
        print(f"\n== {name} : {key or '—'} = {value if key else 'référence'} ({why})")
        print(f"   relancé : {' -> '.join(s.split('_')[0] for s in steps)} ; préavis minimal {min_lead_s(vcfg):.2f} s")
        if a.dry_run:
            continue

        cfg_file = ensure_parent(sens_cfg_dir / f"{name}.yaml")
        cfg_file.write_text("# généré par 61_sensitivity.py : une seule valeur change\n"
                            + yaml.safe_dump(over, allow_unicode=True, sort_keys=False), encoding="utf-8")
        # réutilise ce qui est en amont : mesures du banc toujours, puis traces / prédicteur / préavis si inchangés
        link(BP["bench_dir"], vdata / "bench")
        for j, (_, sub) in enumerate(STEPS[:3]):
            if j < i0:
                link(BP["data"] / sub, vdata / sub)
        env = dict(os.environ, HERALD_CONFIG=str(cfg_file))
        log = ensure_parent(vres / "sensitivity.log")
        t0, ok = time.time(), True
        with open(log, "w", encoding="utf-8") as lf:
            for s in steps:
                cmd = [sys.executable, str(ROOT / s), "--config", str(cfg_file)]
                if s.startswith("62"):
                    cmd += ["--seeds", *map(str, seeds), "--budget", f"{budget:g}"] + (["--jobs", str(a.jobs)] if a.jobs else [])
                lf.write(f"\n$ {' '.join(cmd)}\n")
                lf.flush()
                r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=lf, stderr=subprocess.STDOUT)
                if r.returncode != 0:
                    print(f"   ÉCHEC à {s} : voir {log}")
                    ok = False
                    break
        print(f"   {'terminé' if ok else 'interrompu'} en {(time.time() - t0) / 60:.1f} min")

        row = {"variant": name, "key": key or "", "value": value if key else "", "why": why,
               "min_lead_s": round(min_lead_s(vcfg), 2), "ok": ok}
        ms = vres / "tables" / "model_selection.csv"
        ms = ms if ms.exists() else BP["tables_dir"] / "model_selection.csv"
        if ms.exists():
            m = pd.read_csv(ms)
            w = m[m["selected"].astype(str) == "True"]
            if len(w):
                row.update(model=w["model"].iloc[0], theta=w["theta_at_budget"].iloc[0],
                           recall_val=w["recall_at_budget"].iloc[0])
        iso = vres / "tables" / "iso_efficiency.csv"
        if ok and iso.exists():
            R = pd.read_csv(iso)
            R = R[R["budget_pct"] == budget]
            def pick(pol, col):
                x = R[(R["policy"] == pol) & (R["in_budget"].astype(str) == "True")]
                return float(x[col].iloc[0]) if len(x) else float("nan")
            e3 = pick("B3_herald", "exposure_pct")
            row.update(budget_pct=budget, herald_rho=pick("B3_herald", "param"),
                       herald_exposure_pct=e3, herald_unsafe_100km=pick("B3_herald", "unsafe_per_100km"),
                       herald_lap_overhead_pct=pick("B3_herald", "lap_overhead_pct"),
                       d_exposure_vs_B0=e3 - pick("B0_full", "exposure_pct"),
                       d_exposure_vs_B2=e3 - pick("B2_latency", "exposure_pct"),
                       d_exposure_vs_S2=e3 - pick("S2_nef_garde", "exposure_pct"),
                       conclusion_tient=bool(R["conclusion_tient"].astype(str).eq("True").any()))
        rows.append(row)

    if a.dry_run or not rows:
        return
    df = pd.DataFrame(rows)
    out = ensure_parent(BP["tables_dir"] / "sensitivity.csv")
    df.to_csv(out, index=False)
    cols = [c for c in ["variant", "min_lead_s", "model", "theta", "herald_rho", "herald_lap_overhead_pct",
                        "d_exposure_vs_B0", "d_exposure_vs_B2", "d_exposure_vs_S2", "conclusion_tient"] if c in df]
    print(f"\nSensibilité à efficacité égale (temps de tour ≤ B0 + {budget:g} %) ; "
          "d_ = HERALD - référence, négatif = HERALD meilleur :")
    print(df[cols].to_string(index=False, float_format=lambda v: f"{v:+.2f}"))

    if "d_exposure_vs_B0" in df:
        d = df.dropna(subset=["d_exposure_vs_B0"]).iloc[::-1]
        colors = ["#1565c0" if v == "base" else ("#1f9e89" if t else "#d1495b")
                  for v, t in zip(d["variant"], d.get("conclusion_tient", [True] * len(d)))]
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 0.32 * len(d) + 1.6), sharey=True)
        a1.barh(d["variant"], d["d_exposure_vs_B0"], color=colors)
        a1.axvline(0, color="#444", lw=0.8)
        a1.set_xlabel("exposition HERALD - NEF standard (points de %)")
        a2.barh(d["variant"], d["d_exposure_vs_B2"], color=colors)
        a2.axvline(0, color="#444", lw=0.8)
        a2.set_xlabel("exposition HERALD - règle de latence (points de %)")
        fig.suptitle(f"Sensibilité à temps de tour égal (≤ B0 + {budget:g} %) ; vert : la conclusion tient, rouge : non",
                     fontsize=9)
        fig.tight_layout()
        fd = ensure_parent(BP["fig_dir"] / "fig_sensitivity.png")
        fig.savefig(fd, dpi=150)
        print(f"\ntableau : {out}\nfigure : {fd}")


if __name__ == "__main__":
    main()
