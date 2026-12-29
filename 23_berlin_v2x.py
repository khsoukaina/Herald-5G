#!/usr/bin/env python3
"""23 : traces réelles Berlin V2X (Hernangómez et al., VTC 2023-Spring) -> format de traces HERALD.

Fichier d'entrée : cellular_dataframe.parquet (IEEE DataPort, DOI 10.21227/8cj7-q373), à placer dans
data/berlin/raw/. Ce script ne télécharge rien.

1) inspecter : colonnes, unités, correspondance proposée (écrite dans data/berlin/raw/mapping.yaml, à relire)
      python 23_berlin_v2x.py inspect
2) chiffres pour décider : types de tours, RTT selon la charge, débit montant
      python 23_berlin_v2x.py stats
3) convertir : un fichier par opérateur ; passage = une voiture, une mesure, un tour ; position = « Pos in Ref Round »
      python 23_berlin_v2x.py convert --auto-window 3            RTT seul (tours « delay »), tronçon de 3 km le plus exposé
      python 23_berlin_v2x.py convert --auto-window 3 --qos both RTT + débit montant (tours « datarate » montants)
      python 23_berlin_v2x.py convert --km 4.0 7.0               tronçon choisi à la main

Sorties : data/berlin/raw/berlin_<opérateur>.csv (colonnes run_id, t, lat, lon, rtt_ms, ul_mbps, rsrp, rsrq, sinr, cell_id),
data/berlin/raw/berlin_summary.json, et config/berlin.yaml s'il n'existe pas encore (jamais écrasé).
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from herald.config import load_config  # noqa: E402

RAW = ROOT / "data" / "berlin" / "raw"
R_EARTH = 6371000.0
PATTERNS = {
    "time": [r"^timestamp$", r"^time(stamp)?(_utc)?$", r"^date_?time$", r"time"],
    "lat": [r"^lat(itude)?$", r"lat"],
    "lon": [r"^lon(gitude)?$", r"^lng$", r"lon"],
    "device": [r"^device$", r"^pc$", r"^pc_?id$", r"^car$", r"^vehicle", r"device"],
    "operator": [r"^operator$", r"^mno$", r"operator", r"provider"],
    "round": [r"^round$", r"^lap$", r"round"],
    "rtt_ms": [r"^ping(_ms)?$", r"ping", r"^rtt", r"latency", r"^delay"],
    "ul_rate": [r"datarate.*ul|ul.*datarate", r"^ul_?(throughput|rate|datarate|tput)", r"(uplink|^ul).*(throughput|rate|tput)"],
    "rsrp": [r"^rsrp$", r"pcell.*rsrp", r"rsrp"],
    "rsrq": [r"^rsrq$", r"pcell.*rsrq", r"rsrq"],
    "sinr": [r"^s(i)?nr$", r"pcell.*s(i)?nr", r"s(i)?nr"],
}


def load(path: Path) -> pd.DataFrame:
    if not path.exists():
        sys.exit(f"fichier absent : {path}\nTéléchargez cellular_dataframe.parquet depuis IEEE DataPort "
                 "(DOI 10.21227/8cj7-q373) et placez-le dans data/berlin/raw/")
    df = pd.read_parquet(path)
    if isinstance(df.index, pd.DatetimeIndex) or df.index.name:
        df = df.reset_index()
    return df


def detect(df: pd.DataFrame) -> tuple[dict, dict]:
    cols = list(df.columns)
    found, alts = {}, {}
    for key, pats in PATTERNS.items():
        hits = []
        for p in pats:
            for c in cols:
                if re.search(p, str(c), re.I) and c not in hits:
                    if key == "ul_rate" and re.search(r"(^|_)dl|down", str(c), re.I):
                        continue
                    if key == "rtt_ms" and re.search(r"jitter", str(c), re.I):
                        continue
                    hits.append(c)
        found[key] = hits[0] if hits else None
        alts[key] = hits[1:6]
    return found, alts


def to_seconds(s: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(s):
        s = pd.to_datetime(s, utc=True)
        return (s - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
    x = pd.to_numeric(s, errors="coerce").astype(float)
    med = float(np.nanmedian(x))
    if med > 1e17:
        return x / 1e9
    if med > 1e14:
        return x / 1e6
    if med > 1e11:
        return x / 1e3
    if med > 1e8:
        return x
    dt = pd.to_datetime(s, errors="coerce", utc=True)
    return (dt - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()


def rtt_to_ms(x: pd.Series) -> tuple[pd.Series, str]:
    med = float(np.nanmedian(x)) if x.notna().any() else np.nan
    if np.isfinite(med) and med < 1.0:
        return x * 1000.0, "secondes -> ms"
    return x, "ms"


def rate_to_mbps(x: pd.Series) -> tuple[pd.Series, str]:
    med = float(np.nanmedian(x[x > 0])) if (x > 0).any() else np.nan
    if np.isfinite(med) and med > 1e4:
        return x / 1e6, "bit/s -> Mbit/s"
    if np.isfinite(med) and med > 500:
        return x / 1e3, "kbit/s -> Mbit/s"
    return x, "Mbit/s"


def cmd_inspect(a):
    df = load(Path(a.input))
    print(f"== {a.input} : {len(df):,} lignes, {df.shape[1]} colonnes\n")
    info = pd.DataFrame({"type": df.dtypes.astype(str), "rempli_%": (100 * df.notna().mean()).round(1)})
    with pd.option_context("display.max_rows", 400, "display.width", 160):
        print(info.to_string())
        print("\n== 3 premières lignes")
        print(df.head(3).T.to_string())
    found, alts = detect(df)
    print("\n== correspondance proposée (À RELIRE)")
    for k, v in found.items():
        extra = f"   autres candidats : {alts[k]}" if alts[k] else ""
        print(f"   {k:9s} -> {v}{extra}")
    for k in ("operator", "device", "round"):
        if found.get(k):
            print(f"\n== valeurs de « {found[k]} »\n{df[found[k]].value_counts().head(12).to_string()}")
    if found.get("rtt_ms"):
        r, unit = rtt_to_ms(pd.to_numeric(df[found["rtt_ms"]], errors="coerce"))
        filled = r.notna().mean()
        r = r.dropna()
        thr = float(load_config(a.config)["requirement"]["rtt_ms"])
        print(f"\n== RTT ({unit}) : rempli {filled:.0%}, médiane {r.median():.1f} ms, p95 {r.quantile(.95):.1f} ms, "
              f"≥ {thr:g} ms : {(r >= thr).mean():.2%} des mesures")
    if found.get("ul_rate"):
        u, unit = rate_to_mbps(pd.to_numeric(df[found["ul_rate"]], errors="coerce"))
        hi = u[u > 1.0]
        print(f"== débit montant ({unit}) : rempli {u.notna().mean():.0%} ; sur les tours à haut débit (> 1 Mbit/s) : "
              f"médiane {hi.median():.1f} Mbit/s ; sous 8 / 16 / 32 Mbit/s : "
              f"{(hi <= 8).mean():.0%} / {(hi <= 16).mean():.0%} / {(hi <= 32).mean():.0%}")
    out = RAW / "mapping.yaml"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("# correspondance colonnes Berlin V2X -> HERALD (générée par 23 inspect ; à relire)\n"
                       + yaml.safe_dump(found, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(f"\ncorrespondance écrite : {out} (relisez-la avant « convert »)")
    else:
        print(f"\n{out} existe déjà : non modifié")


# Colonnes du vrai fichier Berlin V2X (cellular_dataframe.parquet), vues avec « inspect »
COL = {"time": "timestamp", "lat": "Latitude", "lon": "Longitude", "device": "device", "operator": "operator",
       "meas": "measurement", "pos": "Pos in Ref Round", "ping": "ping_ms", "rate": "datarate",
       "qos": "measured_qos", "dir": "direction", "target": "target_datarate", "mode": "drive_mode"}
FEATS = {"rsrp": "PCell_RSRP_max", "rsrq": "PCell_RSRQ_max", "sinr": "PCell_SNR_1", "cell_id": "PCell_Cell_ID"}


def check_columns(df):
    miss = [c for c in list(COL.values()) + list(FEATS.values()) if c not in df.columns]
    if miss:
        sys.exit(f"colonnes attendues absentes du fichier : {miss}")


def cmd_stats(a):
    """Ce qu'il faut savoir avant de choisir : types de tours, RTT selon la charge, débit montant."""
    df = load(Path(a.input))
    check_columns(df)
    thr = float(load_config(a.config)["requirement"]["rtt_ms"])
    print("== types de mesures (measured_qos × direction × débit visé)")
    print(df.groupby([COL["qos"], COL["dir"], COL["target"]]).size().rename("lignes").to_string())
    print("\n== RTT (ping_ms) selon le type de tour")
    for q, g in df.groupby(COL["qos"]):
        r = g[COL["ping"]].dropna()
        if len(r):
            print(f"   {q:9s} : {len(r):7,} mesures, médiane {r.median():7.1f} ms, p95 {r.quantile(.95):7.1f} ms, "
                  f"≥ {thr:g} ms : {(r >= thr).mean():6.1%}")
    up = df[(df[COL["qos"]] == "datarate") & (df[COL["dir"]] == "uplink")][COL["rate"]].dropna() / 1e6
    if len(up):
        print(f"\n== débit montant mesuré (tours « datarate », sens montant) : {len(up):,} mesures, médiane "
              f"{up.median():.1f} Mbit/s, p05 {up.quantile(.05):.1f} ; sous 8 / 16 / 32 Mbit/s : "
              f"{(up <= 8).mean():.0%} / {(up <= 16).mean():.0%} / {(up <= 32).mean():.0%}")
    pos = df[COL["pos"]].dropna()
    print(f"\n== position sur le tour de référence : 0 -> {pos.max() / 1000:.1f} km ; "
          f"{df[COL['meas']].nunique()} mesures (measurement), modes {sorted(df[COL['mode']].dropna().unique())}")


def cmd_convert(a):
    cfg = load_config(a.config)
    thr_rtt = float(cfg["requirement"]["rtt_ms"])
    df = load(Path(a.input))
    check_columns(df)
    d = pd.DataFrame({"t": to_seconds(df[COL["time"]]), "lat": df[COL["lat"]], "lon": df[COL["lon"]],
                      "pos": df[COL["pos"]], "device": df[COL["device"]].astype(str),
                      "operator": "op" + df[COL["operator"]].astype(str), "meas": df[COL["meas"]],
                      "qos": df[COL["qos"]].astype(str), "dir": df[COL["dir"]].astype(str)})
    # RTT : seulement les tours prévus pour mesurer le délai (bas débit), sinon c'est l'attente d'un lien saturé
    d["rtt_ms"] = np.where(d["qos"] == "delay", df[COL["ping"]], np.nan) if a.rtt_from == "delay" else df[COL["ping"]]
    # débit montant : seulement les tours « datarate » dans le sens montant (capacité mesurée)
    up = (d["qos"] == "datarate") & (d["dir"] == "uplink")
    d["ul_mbps"] = np.where(up, df[COL["rate"]] / 1e6, np.nan) if a.qos == "both" else np.nan
    for k, c in FEATS.items():
        d[k] = pd.to_numeric(df[c], errors="coerce")
    d = d.dropna(subset=["t"])
    keep_type = d["rtt_ms"].notna() | d["ul_mbps"].notna()
    print(f"lignes avec une mesure d'exigence : {keep_type.mean():.0%} "
          f"(RTT : {d['rtt_ms'].notna().mean():.0%}, débit montant : {d['ul_mbps'].notna().mean():.0%})")

    # 1 Hz par voiture et par mesure
    d["tb"] = np.floor(d["t"])
    num = ["lat", "lon", "pos", "rtt_ms", "ul_mbps"] + list(FEATS)
    d = d.groupby(["operator", "device", "meas", "tb"], as_index=False)[num].agg(
        {**{c: "mean" for c in num if c != "cell_id"}, "cell_id": "last"}).rename(columns={"tb": "t"})

    # position, latitude, longitude interpolées dans le temps sur les trous GPS de 120 s au plus (tunnel, ponts)
    d = d.sort_values(["operator", "device", "meas", "t"]).reset_index(drop=True)
    gps_gap = d["pos"].isna().mean()
    for c in ("pos", "lat", "lon"):
        d[c] = d.groupby(["operator", "device", "meas"])[c].transform(
            lambda x: x.interpolate(limit=120, limit_area="inside"))
    d = d.dropna(subset=["lat", "lon", "pos"])
    print(f"positions manquantes avant interpolation : {gps_gap:.1%} ; après : 0 % (trous > 120 s écartés)")
    # passages : une voiture, une mesure, un tour (la position revient à 0 ou trou > 300 s), tous types de tours mêlés :
    # le RTT ne vaut que sur les tronçons « delay », le débit montant que sur les tronçons « datarate » montants
    key = d["operator"] + "|" + d["device"] + "|" + d["meas"].astype(str)
    new = (key != key.shift()) | (d["t"].diff() > 300) | (d["pos"].diff() < -5000)
    d["run_id"] = (d["operator"] + "_" + d["device"] + "_m" + d["meas"].astype(str) + "_" + new.cumsum().astype(str))
    L = float(d["pos"].max())
    print(f"{d['run_id'].nunique()} passages bruts ; tour de référence {L / 1000:.1f} km")

    d["bin"] = (d["pos"] // 100).astype(int)
    bins_of = d.groupby("run_id")["bin"].agg(lambda x: set(x.tolist()))
    req_bins = d[d["rtt_ms"].notna() | d["ul_mbps"].notna()].groupby("run_id")["bin"].agg(lambda x: set(x.tolist()))

    def passes_covering(b0, nb):
        want = set(range(b0, b0 + nb))
        return [r for r, s in bins_of.items() if len(s & want) >= a.min_cover * nb and len(req_bins.get(r, set()) & want) > 0]

    lo, hi = 0.0, L
    if a.km:
        lo, hi = 1000 * a.km[0], 1000 * a.km[1]
    elif a.auto_window:
        w = 1000 * a.auto_window
        nb = int(w // 100)
        ul_thr = cfg["requirement"].get("ul_mbps")
        m = d["rtt_ms"].notna() | (d["ul_mbps"].notna() if ul_thr is not None else False)
        badv = (d["rtt_ms"] >= thr_rtt) | ((d["ul_mbps"] <= float(ul_thr)) if ul_thr is not None else False)
        share = badv[m].groupby(d.loc[m, "bin"]).mean().reindex(range(int(L // 100) + 1), fill_value=0.0)
        cand = []
        for b0 in range(0, max(1, int((L - w) // 100) + 1)):
            cand.append((b0, float(share.iloc[b0:b0 + nb].mean()), len(passes_covering(b0, nb))))
        cand = pd.DataFrame(cand, columns=["b0", "share", "passes"])
        ok = cand[cand["passes"] >= a.min_passes]
        pick = (ok if not ok.empty else cand.sort_values("passes", ascending=False).head(1)).sort_values("share").iloc[-1]
        lo, hi = 100.0 * pick["b0"], 100.0 * pick["b0"] + w
        crit = f"RTT ≥ {thr_rtt:g} ms" + (f" ou débit montant ≤ {float(ul_thr):g} Mbit/s" if ul_thr is not None else "")
        print(f"tronçons de {a.auto_window:g} km les plus exposés (passages couvrant ≥ {a.min_cover:.0%} du tronçon) :")
        top = cand.sort_values("share", ascending=False).head(6)
        for _, c in top.iterrows():
            print(f"   {c['b0'] / 10:5.1f} -> {(c['b0'] + nb) / 10:5.1f} km : {c['share']:.1%} des mesures dégradées, "
                  f"{int(c['passes'])} passages")
        if ok.empty:
            print(f"ATTENTION : aucun tronçon couvert par {a.min_passes} passages ; pris le mieux couvert")
        print(f"tronçon retenu : {lo / 1000:.1f} -> {hi / 1000:.1f} km ({crit} : {pick['share']:.1%} des mesures, "
              f"contre {badv[m].mean():.1%} sur tout le tour ; {int(pick['passes'])} passages)")
    keep = passes_covering(int(lo // 100), max(1, int((hi - lo) // 100)))
    d = d[(d["pos"] >= lo) & (d["pos"] < hi) & d["run_id"].isin(keep)].drop(columns="bin").copy()

    feats = list(FEATS)
    summary = {"input": str(a.input), "route_km": round(L / 1000, 2), "window_km": [lo / 1000, hi / 1000],
               "rtt_from": a.rtt_from, "qos": a.qos, "features": feats, "files": {}}
    cols = ["run_id", "t", "lat", "lon", "rtt_ms", "ul_mbps"] + feats
    for op, g in d.groupby("operator"):
        f = RAW / f"berlin_{op}.csv"
        g.sort_values(["run_id", "t"])[cols].to_csv(f, index=False)
        r = g["rtt_ms"].dropna()
        summary["files"][str(f.relative_to(ROOT))] = {
            "passages": int(g["run_id"].nunique()), "points": int(len(g)),
            "rtt_ge_req_pct": round(100 * float((r >= thr_rtt).mean()), 2) if len(r) else None,
            "rtt_filled_pct": round(100 * float(g["rtt_ms"].notna().mean()), 1),
            "ul_filled_pct": round(100 * float(g["ul_mbps"].notna().mean()), 1)}
        u = g["ul_mbps"].dropna()
        ul_thr2 = cfg["requirement"].get("ul_mbps")
        ul_txt = f", débit ≤ {float(ul_thr2):g} Mbit/s : {(u <= float(ul_thr2)).mean():.1%}" if ul_thr2 is not None and len(u) else ""
        print(f"-> {f.relative_to(ROOT)} : {g['run_id'].nunique()} passages, {len(g):,} points ; RTT ≥ {thr_rtt:g} ms : "
              f"{(r >= thr_rtt).mean():.1%}{ul_txt} ; passages avec RTT {g.groupby('run_id')['rtt_ms'].count().gt(0).sum()}, "
              f"avec débit montant {g.groupby('run_id')['ul_mbps'].count().gt(0).sum()}")
    (RAW / "berlin_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    cf = ROOT / "config" / "berlin.yaml"
    files = sorted(summary["files"])
    if not cf.exists():
        cf.write_text(f"""# Traces RÉELLES Berlin V2X rejouées dans free5GC (généré par 23_berlin_v2x.py ; modifiable)
# Source : Hernangómez et al., « Berlin V2X », IEEE VTC 2023-Spring ; IEEE DataPort, DOI 10.21227/8cj7-q373
# Tronçon : {lo / 1000:.1f} -> {hi / 1000:.1f} km du tour de référence ; RTT : tours « {a.rtt_from} » ; exigences : {a.qos}
extends: herald.yaml
project:
  data_dir: data/berlin
  results_dir: results/berlin
traces:
  files: ["{files[0]}"]          # un opérateur ; autres fichiers : {files}
  columns:
    time: t
    time_format: seconds
    lat: lat
    lon: lon
    run_id: run_id
    rtt_ms: rtt_ms
    ul_mbps: ul_mbps
    features: {feats}
  run_gap_s: 120
""", encoding="utf-8")
        print(f"configuration écrite : {cf.relative_to(ROOT)}")
    else:
        print(f"{cf.relative_to(ROOT)} existe déjà : non modifiée")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["inspect", "stats", "convert"])
    ap.add_argument("--input", default=str(RAW / "cellular_dataframe.parquet"))
    ap.add_argument("--config", default=str(ROOT / "config" / "herald.yaml"), help="pour les seuils d'exigence")
    ap.add_argument("--qos", choices=["rtt", "both"], default="rtt",
                    help="exigence : rtt (RTT seul) ou both (RTT + débit montant)")
    ap.add_argument("--rtt-from", choices=["delay", "all"], default="delay",
                    help="RTT pris dans les tours « delay » seulement (défaut) ou dans tous les tours")
    ap.add_argument("--km", type=float, nargs=2, metavar=("DEBUT", "FIN"), help="tronçon de ligne en km")
    ap.add_argument("--auto-window", type=float, help="longueur (km) du tronçon le plus exposé à garder")
    ap.add_argument("--min-passes", type=int, default=40, help="passages minimum couvrant le tronçon (tous opérateurs)")
    ap.add_argument("--min-cover", type=float, default=0.8, help="part minimale du tronçon couverte par un passage")
    a = ap.parse_args()
    {"inspect": cmd_inspect, "stats": cmd_stats, "convert": cmd_convert}[a.action](a)


if __name__ == "__main__":
    main()
