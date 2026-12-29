#!/usr/bin/env python3
"""Étape 67 : le moniteur de contrat (SPRT + CUSUM) détecte-t-il une rupture de la promesse de préavis,
sans fausse alarme quand la promesse est tenue ?

Trois runs par graine, mêmes réglages SUMO que 63 :
  H0      pas de rupture, moniteur actif       -> toute alarme est une FAUSSE alarme
  H1-on   rupture à t = breach_at, moniteur actif   -> alarme après breach_at = détection
  H1-off  rupture à t = breach_at, sans moniteur    -> référence (entrées trop rapides sans repli)

  python 67_monitor_check.py --config config/berlin.yaml --rewarn on --brake-margin 1
Sorties : tables/monitor_check_<réglages>.csv (une ligne par run) et le résumé à l'écran.
"""
import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from herald.config import ROOT, ensure_parent, load_config, paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--rewarn", choices=["on", "off"], required=True)
    ap.add_argument("--brake-margin", required=True, help="marge en m (ex. 1) ou « none »")
    ap.add_argument("--policy", default="B4_herald_fleet")
    ap.add_argument("--breach-at", type=float, help="défaut : sweep.breach.at_s")
    ap.add_argument("--breach-delta", type=float, help="défaut : sweep.breach.delta_s")
    ap.add_argument("--notice", choices=["offline", "bench"])
    ap.add_argument("--schedule", choices=["model", "passes"])
    ap.add_argument("--rho", type=float, help="budget de risque de la politique (ex. le ρ retenu par 62)")
    ap.add_argument("--seeds", type=int, nargs="*")
    ap.add_argument("--jobs", type=int)
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    br = cfg["sweep"]["breach"]
    at = float(a.breach_at if a.breach_at is not None else br["at_s"])
    delta = float(a.breach_delta if a.breach_delta is not None else br["delta_s"])
    bm = None if a.brake_margin.lower() == "none" else float(a.brake_margin)
    tag = (f"rw{a.rewarn}_bm{'none' if bm is None else f'{bm:g}'}" + (f"_n{a.notice}" if a.notice else "")
           + (f"_sch{a.schedule}" if a.schedule else "") + (f"_rho{a.rho:g}" if a.rho is not None else ""))
    seeds = a.seeds or cfg["benchmark"]["seeds"]
    out_dir = Path(P["results"]) / f"monitor_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*.json"):
        f.unlink()
    cases = {"H0": [], "H1-on": ["--breach-at", str(at), "--breach-delta", str(delta)],
             "H1-off": ["--breach-at", str(at), "--breach-delta", str(delta)]}
    mon = {"H0": "on", "H1-on": "on", "H1-off": "off"}
    print(f"{a.policy} ; rupture : +{delta:g} s de retard à t = {at:g} s ; {len(seeds)} graines × 3 cas")

    def run(job):
        case, s = job
        cmd = [sys.executable, str(ROOT / "41_run_closed_loop.py"), "--policy", a.policy, "--seed", str(s),
               "--rewarn", a.rewarn, "--monitor", mon[case], "--out", f"../monitor_{tag}/{case}_s{s}.json"] + cases[case]
        if bm is not None:
            cmd += ["--brake-margin", str(bm)]
        if a.notice:
            cmd += ["--notice", a.notice]
        if a.rho is not None:
            cmd += ["--rho", str(a.rho)]
        if a.schedule:
            cmd += ["--schedule", a.schedule]
        if a.config:
            cmd += ["--config", a.config]
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
        tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
        return case, s, r.returncode, tail[0]

    jobs = [(c, s) for c in cases for s in seeds]
    with ThreadPoolExecutor(max_workers=int(a.jobs or cfg["sweep"]["jobs"])) as ex:
        for i, (c, s, code, tail) in enumerate(ex.map(run, jobs), 1):
            print(f"[{i}/{len(jobs)}] {'ok' if code == 0 else 'ÉCHEC'} {c} graine {s} {'' if code == 0 else tail}",
                  flush=True)

    rows = []
    for f in sorted(out_dir.glob("*.json")):
        r = json.load(open(f, encoding="utf-8"))
        r["case"] = f.stem.rsplit("_s", 1)[0]
        rows.append(r)
    if not rows:
        sys.exit("aucun run réussi : relancez une commande 41 à la main pour voir l'erreur")
    d = pd.DataFrame(rows)
    keep = ["case", "seed", "monitor_alarm_by", "monitor_alarm_t", "breach_at", "exposure", "hits",
            "hits_after_breach", "unsafe_after_breach", "unsafe_breach_undetected", "mean_lap_s",
            "sprt_tests", "sprt_no_promise", "sprt_promise_share", "sprt_violation_rate", "sprt_eps_mean",
            "cusum_thr_s", "cusum_p0", "cusum_p1"]
    d = d[[c for c in keep if c in d.columns]].sort_values(["case", "seed"])
    tab = ensure_parent(Path(P["tables_dir"]) / f"monitor_check_{tag}.csv")
    d.to_csv(tab, index=False)
    print("\n" + d.to_string(index=False))

    h0 = d[d["case"] == "H0"]
    on = d[d["case"] == "H1-on"]
    off = d[d["case"] == "H1-off"]
    fa = h0["monitor_alarm_t"].notna()
    early = on["monitor_alarm_t"].notna() & (on["monitor_alarm_t"] < at)
    det = on["monitor_alarm_t"].notna() & (on["monitor_alarm_t"] >= at)
    delay = (on.loc[det, "monitor_alarm_t"] - at)
    print("\nRésumé :")
    print(f"  fausses alarmes sans rupture (H0) : {int(fa.sum())}/{len(h0)} run(s)"
          + (f", à t médian {h0.loc[fa, 'monitor_alarm_t'].median():.0f} s" if fa.any() else ""))
    print(f"  avec rupture : {int(det.sum())}/{len(on)} détectée(s) après la rupture, "
          f"{int(early.sum())} alarme(s) AVANT la rupture (fausses alarmes)")
    if len(delay):
        print(f"  délai de détection : médiane {delay.median():.0f} s (min {delay.min():.0f}, max {delay.max():.0f})")
    if len(on) and len(off):
        print(f"  entrées trop rapides après la rupture : {off['unsafe_after_breach'].mean():.1f} sans moniteur, "
              f"{on['unsafe_after_breach'].mean():.1f} avec (dont {on['unsafe_breach_undetected'].mean():.1f} "
              "avant que le moniteur ne réagisse)")
    if "sprt_violation_rate" in h0 and h0["sprt_tests"].sum() > 0:
        print(f"  sans rupture : promesse violée sur {h0['sprt_violation_rate'].mean():.1%} des passages testés "
              f"pour un ε promis de {h0['sprt_eps_mean'].mean():.1%} "
              "(si nettement plus : la promesse est mal calibrée ; si proche : réglage du SPRT trop sensible)")
    if "sprt_promise_share" in h0:
        print(f"  passages sur des tronçons où la loi promet un préavis (ε <= seuil) : "
              f"{h0['sprt_promise_share'].mean():.1%} ; les autres ne sont pas testés par le SPRT")
    if "cusum_p0" in h0 and len(h0):
        r0 = h0.iloc[0]
        print(f"  CUSUM robuste : seuil {r0['cusum_thr_s']:.2f} s, part au-dessus sous H0 {r0['cusum_p0']:.1%}, "
              f"pour un retard de cusum_shift_s : {r0['cusum_p1']:.1%}")
    verdict = ("OK : le moniteur ne se déclenche que sur une vraie rupture"
               if not fa.any() and not early.any() and det.all()
               else "À REVOIR : fausses alarmes ou ruptures manquées (voir le tableau)")
    print(f"  verdict : {verdict}\ntableau : {tab}")


if __name__ == "__main__":
    main()
