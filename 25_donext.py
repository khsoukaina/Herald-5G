#!/usr/bin/env python3
"""25 : traces 5G DoNext (Schippers et al., IEEE TMLCN 2025 ; TU Dortmund, CC BY 4.0, DOI 10.17877/TUDODATA-2026-T6MYPO)
-> même format de traces HERALD que Berlin V2X (23), pour rejouer TOUTE la chaîne avec les mêmes exigences et réglages.

Sous-ensemble visé : H-Bahn, la navette suspendue automatique du campus de Dortmund. Mesures par un modem 5G dédié
(Quectel RM520N) sur un trajet fixe parcouru plusieurs fois par jour : c'est l'analogue le plus proche d'une ligne
de navettes. Le papier indique que les dates et heures exactes ont été retirées des mesures MOBILES (téléphones) ;
le sous-ensemble Mobile n'est donc utilisable que si un temps exploitable subsiste (voir « inspect »).
Ce script ne télécharge rien : dézipper DoNext dans data/donext/raw/ (un dossier par sous-ensemble, ex. H-Bahn/).

  python 25_donext.py inspect                       colonnes, temps, intervalles, technologies -> mapping.yaml (à relire)
  python 25_donext.py convert                       séries 1 Hz par passage -> data/donext/raw/donext_<sous-ens.>_<mno>.csv
  python 25_donext.py convert --rat 5g --direction both

Choix (identiques à Berlin V2X, pour des résultats comparables) :
- exigences, modèle, loi de vitesse, SUMO : hérités de config/berlin.yaml (config/donext.yaml « extends » berlin.yaml) ;
- 1 Hz ; RTT = médiane des serveurs pingés à cet instant, tenue jusqu'au ping suivant (au plus --rtt-hold s) ;
  un ping perdu (délai dépassé, RTT absent ou ≤ 0 alors qu'une mesure a eu lieu) = RTT de 1000 ms (dégradé) ;
- débit montant : mesures iperf3 montantes (UDP si présentes), tenues pendant la durée du transfert ;
- passage = un parcours d'un terminus à l'autre (demi-tour détecté par le cap avant et après l'arrêt) ;
  on garde l'itinéraire le plus parcouru, et seulement les passages qui le couvrent presque entièrement.
"""
import argparse
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from herald.config import load_config  # noqa: E402

RAW = ROOT / "data" / "donext" / "raw"
R_EARTH = 6371000.0
LOSS_RTT_MS = 1000.0

# rôle -> motifs (ordre de préférence), insensibles à la casse
P = {
    "time": [r"^timestamp$", r"^time_?stamp", r"^date_?time$", r"^datetime", r"^time$", r"^t$", r"unix", r"time(?!.*day)",
             r"^date$"],
    "tod": [r"time_?of_?day", r"^tod$", r"daytime", r"clock"],
    "session": [r"^session", r"session_?id", r"measurement_?id", r"^run_?id", r"^drive", r"^trip", r"^ride", r"^journey",
                r"^track_?id"],
    "device": [r"^device", r"^modem", r"^hardware"],
    "network": [r"^network$", r"^network_?type$"],
    "server": [r"^server", r"server_?ip", r"^host", r"^target", r"^destination"],
    "tstart": [r"timestamp_?start", r"start_?time", r"^start$", r"time_?start"],
    "tend": [r"timestamp_?end", r"end_?time", r"^end$", r"time_?end"],
    "lat": [r"^lat(itude)?$", r"^gps_?lat", r"lat"],
    "lon": [r"^lon(gitude)?$", r"^lng$", r"^gps_?lon", r"lon"],
    "speed": [r"^velocity", r"^speed", r"velocity|speed"],
    "bearing": [r"^bearing", r"^heading", r"bearing|heading|course"],
    "rat": [r"^technology", r"^tech", r"^rat$", r"^network$", r"network_?type", r"access_?tech", r"^generation",
            r"^network_?mode", r"^nw_?type"],
    "mno": [r"^mno", r"operator", r"provider", r"^plmn", r"^carrier"],
    "loss": [r"loss", r"lost", r"timeout", r"timed_?out", r"^success", r"^ok$", r"^failed", r"^error"],
    "direction": [r"^direction", r"^dir$", r"^mode$", r"up_?down", r"^link"],
    "protocol": [r"^protocol", r"^proto", r"^transport"],
    "duration": [r"duration", r"elapsed", r"^seconds$", r"time_?s$"],
}
RTT_PAT = r"(rtt|ping|latency|delay)"
RTT_SKIP = r"(jitter|loss|std|dev|var|count|num|no_|packet|size|ttl|seq|server|host|ip$|target|timeout|^min|^max|min_|max_)"
RATE_PAT = r"(data_?rate|datarate|throughput|bitrate|bit_?rate|bandwidth_?measured|mbit|mbps|bps|goodput|speed_?test)"
FEAT = {  # caractéristiques radio, 5G (SS-*) d'abord
    "ss_rsrp": r"(ss|nr|5g)[_\- ]?rsrp", "ss_rsrq": r"(ss|nr|5g)[_\- ]?rsrq", "ss_sinr": r"(ss|nr|5g)[_\- ]?s(i)?nr",
    "rsrp": r"(^|[^s_\-a-z])rsrp|^rsrp", "rsrq": r"(^|[^s_\-a-z])rsrq|^rsrq", "sinr": r"(^|[^s_\-a-z])s(i)?nr|^s(i)?nr",
    "rssi": r"rssi", "cqi": r"cqi", "ta": r"^ta$|timing_?advance", "bandwidth": r"bandwidth(?!.*measured)|^bw",
    "mcs": r"^mcs", "ptx": r"tx_?power|ptx|transmit", "ri": r"rank", "pci": r"^pci|nr_?pci|physical_?cell",
    "cell_id": r"^eci$|cell_?id|^nci$|^ci$", "arfcn": r"arfcn|earfcn|frequency",
}
FILES = {"latency": r"latency", "rate": r"iperf", "rate_alt": r"datarate|data_rate|throughput",
         "cell": r"^cell|serving|passive"}
MODEM = r"(?i)(?:rm5\d\d|rm[0-9]{3}q|quectel|modem)"


# ---------------------------------------------------------------------------------------------- lecture
def sniff(path: Path) -> tuple[str, str]:
    head = path.open("r", encoding="utf-8", errors="replace").read(200_000).splitlines()[:2000]
    sep = ";" if sum(l.count(";") for l in head[:50]) >= sum(l.count(",") for l in head[:50]) else ","
    body = "\n".join(head[1:])
    dec = "," if sep == ";" and len(re.findall(r"(?<![\d.])-?\d+,\d+(?![\d,])", body)) > 5 * len(
        re.findall(r"(?<![\d,])-?\d+\.\d+(?![\d.])", body)) + 5 else "."
    return sep, dec


def read(path: Path, nrows=None, usecols=None) -> pd.DataFrame:
    sep, dec = sniff(path)
    return pd.read_csv(path, sep=sep, decimal=dec, nrows=nrows, usecols=usecols, low_memory=False)


def find(cols, role):
    for pat in P[role]:
        for c in cols:
            if re.search(pat, str(c), re.I):
                return c
    return None


def find_rtt(df):
    out = []
    for c in df.columns:
        n = str(c)
        if re.search(RTT_PAT, n, re.I) and not re.search(RTT_SKIP, n, re.I) and \
                pd.to_numeric(df[c], errors="coerce").notna().mean() > 0.2:
            out.append(c)
    mean_like = [c for c in out if re.search(r"(avg|mean|median)", str(c), re.I)]
    return mean_like or [c for c in out if not re.search(r"(min|max)", str(c), re.I)] or out


def find_rate(df):
    out = [c for c in df.columns if re.search(RATE_PAT, str(c), re.I) and not re.search(r"(target|config|set|max|limit)",
                                                                                           str(c), re.I)
           and pd.to_numeric(df[c], errors="coerce").notna().mean() > 0.2]
    return out[0] if out else None


def find_feats(df):
    got = {}
    for k, pat in FEAT.items():
        for c in df.columns:
            if c in got.values() or re.search(r"neigh", str(c), re.I):
                continue
            if re.search(pat, str(c), re.I) and pd.to_numeric(df[c], errors="coerce").notna().mean() > 0.05:
                got[k] = c
                break
    return got


def parse_time(s: pd.Series) -> tuple[pd.Series, str]:
    """Secondes. Type : epoch (absolu), relative (secondes depuis un début), tod (heure du jour seule), none."""
    x = pd.to_numeric(s, errors="coerce")
    if x.notna().mean() > 0.9:
        v = float(x.median())
        if v > 1e11:
            return x / 1000.0, "epoch"
        if v > 1e8:
            return x, "epoch"
        return x.astype(float), "relative"
    st = s.astype(str).str.strip()
    if st.str.match(r"^\d{1,2}:\d{2}(:\d{2}([.,]\d+)?)?$").mean() > 0.9:      # heure du jour seule
        td = pd.to_timedelta(st.str.replace(",", ".", regex=False).where(st.str.count(":") == 2, st + ":00"),
                             errors="coerce")
        return td.dt.total_seconds(), "tod"
    dt = pd.to_datetime(s, errors="coerce", utc=True)
    if dt.notna().mean() > 0.9:
        if (dt.dt.year <= 1971).mean() > 0.9:          # heure sans date (1900/1970)
            sec = dt.dt.hour * 3600 + dt.dt.minute * 60 + dt.dt.second + dt.dt.microsecond / 1e6
            return sec.astype(float), "tod"
        return (dt - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds(), "epoch"
    td = pd.to_timedelta(s.astype(str), errors="coerce")
    if td.notna().mean() > 0.9:
        return td.dt.total_seconds(), "tod"
    return pd.Series(np.nan, index=s.index), "none"


def files_of(sub: Path) -> dict:
    out = {}
    for f in sorted(sub.glob("*.csv")):
        if re.search(r"neigh|position|location", f.name, re.I):
            continue
        for role, pat in FILES.items():
            if role not in out and re.search(pat, f.stem, re.I) and f not in out.values():
                out[role] = f
                break
    return out


# ---------------------------------------------------------------------------------------------- inspect
def cmd_inspect(a):
    sub = RAW / a.subset
    if not sub.is_dir():
        sys.exit(f"dossier absent : {sub}\nDézippez DoNext dans {RAW}/ (un dossier par sous-ensemble : H-Bahn, Mobile, ...)")
    fs = files_of(sub)
    print(f"sous-ensemble {a.subset} : {', '.join(f'{k}={v.name}' for k, v in fs.items()) or 'aucun CSV reconnu'}")
    readme = sorted(RAW.rglob("[Rr]eadme*"))
    if readme:
        print(f"README trouvé : {readme[0]} (envoyez-le, il décrit toutes les colonnes)")
    mapping = {"subset": a.subset, "files": {}}
    verdict = []
    for role, f in fs.items():
        sep, dec = sniff(f)
        df = read(f, nrows=a.rows)
        print(f"\n=== {f.name} ({role}) : séparateur « {sep} », décimale « {dec} », {len(df.columns)} colonnes, "
              f"{len(df):,} lignes lues (sur {f.stat().st_size / 1e6:.0f} Mo)")
        for c in df.columns:
            v = df[c].dropna()
            ex = ", ".join(map(str, v.astype(str).unique()[:3]))[:70]
            print(f"   {str(c)[:38]:38s} {str(df[c].dtype):8s} rempli {df[c].notna().mean():5.0%}   ex. {ex}")
        m = {"path": str(f.relative_to(ROOT)), "sep": sep, "decimal": dec}
        for r in ("time", "tod", "session", "lat", "lon", "speed", "bearing", "rat", "mno", "device", "server",
                  "tstart", "tend"):
            m[r] = find(df.columns, r)
        if role == "latency":
            m["rtt"] = find_rtt(df)
            m["loss"] = find(df.columns, "loss")
        if role in ("rate", "rate_alt"):
            m["rate"] = find_rate(df)
            for r in ("direction", "protocol", "duration"):
                m[r] = find(df.columns, r)
        if role == "cell" or role == "latency":
            m["features"] = find_feats(df)
        mapping["files"][role] = m
        # temps
        tc = m["time"] or m["tod"]
        if tc:
            t, kind = parse_time(df[tc])
            if kind == "none" and m["tod"] and m["tod"] != tc:
                t, kind = parse_time(df[m["tod"]])
            m["time_kind"] = kind
            key = df[m["session"]].astype(str) if m["session"] else pd.Series("all", index=df.index)
            dtt = t.groupby(key).diff()
            print(f"   -> temps « {tc} » : {kind} ; écart médian entre mesures {dtt.median():.2f} s "
                  f"(p90 {dtt.quantile(0.9):.2f} s) ; ordre croissant dans {(dtt.dropna() >= 0).mean():.0%} des cas")
            verdict.append((role, kind, float(dtt.median()) if dtt.notna().any() else np.nan))
        else:
            m["time_kind"] = "none"
            print("   -> AUCUNE colonne de temps reconnue")
            verdict.append((role, "none", np.nan))
        if m["device"]:
            dv = df[m["device"]].astype(str)
            print(f"   -> appareils : {dv.value_counts().head(5).to_dict()} (gardés : ceux qui contiennent un modem)")
            df = df[dv.str.contains(MODEM, regex=True)]
        if m["rat"]:
            rs = df[m["rat"]].astype(str).replace("nan", "")
            print(f"   -> technologies (colonne « {m['rat']} » remplie à {(rs.str.len() > 0).mean():.0%}) : "
                  f"{rs[rs.str.len() > 0].value_counts(normalize=True).head(6).round(3).to_dict()}")
        if "ss_rsrp" in (find_feats(df) if len(df) else {}):
            print(f"   -> mesures NR (SS-RSRP) présentes sur {df[find_feats(df)['ss_rsrp']].notna().mean():.0%} des lignes "
                  f"du modem : branche 5G NSA active")
        if role == "latency" and len(df):
            rc = [c for c in find_rtt(df)]
            if rc:
                srv = df[m["server"]].astype(str) if m["server"] else pd.Series("tous", index=df.index)
                st = pd.to_numeric(df[rc[0]], errors="coerce").groupby(srv).agg(["count", "median"]).sort_values(
                    "count", ascending=False).head(6)
                print(f"   -> RTT ({rc[0]}) par serveur, modem seulement : "
                      + "; ".join(f"{k} : n={int(r['count'])}, médiane {r['median']:.1f} ms" for k, r in st.iterrows()))
                tt, _ = parse_time(df[m["time"] or m["tod"]])
                ut = pd.Series(np.sort(tt.dropna().unique()))
                print(f"   -> pas entre deux instants de ping (tous serveurs) : médiane {ut.diff().median():.2f} s, "
                      f"p90 {ut.diff().quantile(0.9):.2f} s")
        if role in ("rate", "rate_alt") and m.get("direction") and m.get("rate") and len(df):
            dr = pd.to_numeric(df[m["rate"]], errors="coerce") / 1e6
            grp = [df[m["direction"]].astype(str)] + ([df[m["protocol"]].astype(str)] if m.get("protocol") else [])
            print("   -> débit médian (Mbit/s) par sens et protocole : "
                  + "; ".join(f"{k} : {v:.1f}" for k, v in dr.groupby(grp).median().round(1).items()))
        if m["mno"]:
            print(f"   -> opérateurs : {df[m['mno']].astype(str).value_counts().head(4).to_dict()}")
        if m["session"]:
            print(f"   -> sessions « {m['session']} » : {df[m['session']].nunique()} dans l'extrait")
        if m["lat"] and m["lon"]:
            la, lo = pd.to_numeric(df[m["lat"]], errors="coerce"), pd.to_numeric(df[m["lon"]], errors="coerce")
            print(f"   -> position : lat {la.min():.4f}..{la.max():.4f}, lon {lo.min():.4f}..{lo.max():.4f} "
                  f"(Dortmund ≈ 51.5 / 7.4)")
        for k in ("rtt", "rate", "features", "loss", "direction", "protocol", "duration"):
            if k in m:
                print(f"   -> {k} : {m[k]}")
        if role in ("rate", "rate_alt") and m.get("direction"):
            print(f"   -> sens : {df[m['direction']].astype(str).value_counts().head(4).to_dict()}")
        if role in ("rate", "rate_alt") and m.get("protocol"):
            print(f"   -> protocoles : {df[m['protocol']].astype(str).value_counts().head(4).to_dict()}")
    out = RAW / f"mapping_{a.subset}.yaml"
    out.write_text("# correspondance proposée par 25_donext.py inspect : À RELIRE et corriger si besoin\n"
                   + yaml.safe_dump(mapping, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"\ncorrespondance écrite : {out.relative_to(ROOT)}")
    kinds = {r: k for r, k, _ in verdict}
    ok_time = kinds.get("latency") in ("epoch", "relative", "tod")
    print("\nVERDICT :")
    print(f"   temps sur les mesures de latence : {kinds.get('latency', 'absent')} -> "
          + ("utilisable" if ok_time else "INUTILISABLE pour HERALD (il faut ordonner les mesures dans le temps)"))
    if kinds.get("latency") == "tod":
        print("   heure du jour sans date : passages utilisables ; la variante « horaires réels » de 63 sera sautée")
    lat_dt = next((d for r, _, d in verdict if r == "latency"), np.nan)
    if np.isfinite(lat_dt) and lat_dt == 0:
        print("   plusieurs serveurs au même instant : voir « pas entre deux instants de ping » ci-dessus")
    elif np.isfinite(lat_dt):
        print(f"   pas des pings : {lat_dt:.2f} s -> " + ("fin, comme Berlin V2X" if lat_dt <= 1.5 else
              "grossier : le préavis sera daté à ± ce pas près (à écrire dans le papier)"))
    if not mapping["files"].get("latency"):
        print("   pas de fichier de latence reconnu : impossible")


# ---------------------------------------------------------------------------------------------- convert
DEVICE_RE = MODEM


def load_role(m: dict, extra: list[str]) -> pd.DataFrame:
    cols = [c for c in [m.get("time"), m.get("tod"), m.get("session"), m.get("lat"), m.get("lon"), m.get("speed"),
                        m.get("bearing"), m.get("rat"), m.get("mno"), m.get("device"), m.get("server")] + extra if c]
    f = ROOT / m["path"]
    df = pd.read_csv(f, sep=m["sep"], decimal=m["decimal"], usecols=lambda c: c in set(cols), low_memory=False)
    if m.get("device") and DEVICE_RE:
        dv = df[m["device"]].astype(str)
        keep = dv.str.contains(DEVICE_RE, regex=True)
        print(f"   {Path(m['path']).name} : {int(keep.sum()):,} lignes du modem gardées, {int((~keep).sum()):,} écartées "
              f"({dv[~keep].value_counts().head(3).to_dict()})")
        df = df[keep]
    tc = m.get("time") or m.get("tod")
    t, kind = parse_time(df[tc])
    if kind == "none" and m.get("tod"):
        t, kind = parse_time(df[m["tod"]])
    out = pd.DataFrame({"t": t})
    out["session"] = df[m["session"]].astype(str) if m.get("session") else "s0"
    out["mno"] = df[m["mno"]].astype(str) if m.get("mno") else "mno"
    for k in ("lat", "lon", "speed", "bearing"):
        out[k] = pd.to_numeric(df[m[k]], errors="coerce") if m.get(k) else np.nan
    out["rat"] = df[m["rat"]].astype(str).replace("nan", "") if m.get("rat") else ""
    out["server"] = df[m["server"]].astype(str) if m.get("server") else ""
    for c in extra:
        out[c] = df[c]
    out = out.dropna(subset=["t"])
    if kind == "tod":                                   # passage de minuit dans une session
        out = out.sort_index()
        wrap = out.groupby(["mno", "session"])["t"].diff() < -43200
        out["t"] += 86400 * wrap.groupby([out["mno"], out["session"]]).cumsum()
    return out.sort_values(["mno", "session", "t"]).reset_index(drop=True), kind


def to_mbps(x: pd.Series) -> pd.Series:
    x = pd.to_numeric(x, errors="coerce")
    med = float(x[x > 0].median()) if (x > 0).any() else 0.0
    return x / 1e6 if med > 1e5 else (x / 1e3 if med > 1e3 else x)


def xy(df, lat0, lon0):
    return (np.radians(df["lon"] - lon0) * R_EARTH * math.cos(math.radians(lat0)),
            np.radians(df["lat"] - lat0) * R_EARTH)


def split_passes(g: pd.DataFrame, stop_v: float, stop_s: float, rev_deg: float, gap_s: float) -> np.ndarray:
    """Numéro de passage dans une session : coupure sur trou de temps, ou sur demi-tour à l'arrêt (cap ±rev_deg)."""
    t, x, y = g["t"].to_numpy(), g["x"].to_numpy(), g["y"].to_numpy()
    n = len(t)
    if n < 3:
        return np.zeros(n, dtype=int)
    dt = np.diff(t, prepend=t[0])
    step = np.hypot(np.diff(x, prepend=x[0]), np.diff(y, prepend=y[0]))
    v = np.where(dt > 0, step / np.maximum(dt, 1e-9), 0.0)
    v = pd.Series(v).rolling(5, min_periods=1, center=True).median().to_numpy()
    head = np.degrees(np.arctan2(np.diff(y, prepend=y[0]), np.diff(x, prepend=x[0])))
    moving = v > 1.0
    cut = np.zeros(n, dtype=bool)
    cut[1:] |= dt[1:] > gap_s
    i = 0
    while i < n:                                         # arrêts : v < stop_v pendant au moins stop_s
        if v[i] < stop_v:
            j = i
            while j + 1 < n and v[j + 1] < stop_v:
                j += 1
            if t[j] - t[i] >= stop_s:
                before = np.where(moving[:i] & (t[:i] >= t[i] - 30))[0]
                after = np.where(moving[j + 1:] & (t[j + 1:] <= t[j] + 30))[0] + j + 1
                if len(before) >= 3 and len(after) >= 3:
                    hb = np.radians(head[before])
                    ha = np.radians(head[after])
                    mb = math.degrees(math.atan2(np.sin(hb).mean(), np.cos(hb).mean()))
                    ma = math.degrees(math.atan2(np.sin(ha).mean(), np.cos(ha).mean()))
                    if abs((ma - mb + 180) % 360 - 180) >= rev_deg:
                        cut[(i + j) // 2] = True
            i = j + 1
        else:
            i += 1
    return np.cumsum(cut)


def preview_events(g, thr_rtt, thr_ul, min_bad_s):
    """Même règle que herald.traces.detect_events sur la grille 1 Hz : secondes « mauvaises » consécutives
    (trous ≤ 3 s fusionnés), durée ≥ min_bad_s. Aperçu seulement : 21 compte après projection sur la ligne."""
    br = (g["rtt_ms"] >= thr_rtt).to_numpy()
    bu = (g["ul_mbps"] <= float(thr_ul)).to_numpy() if thr_ul is not None else np.zeros(len(g), bool)
    n = n_r = n_u = gaps = gap_s = 0
    runs = set()
    for rid, h in g.groupby("run_id", sort=False):
        idx = g.index.get_indexer(h.index)
        t, b, r, u = h["t"].to_numpy(), br[idx] | bu[idx], br[idx], bu[idx]
        i = 0
        while i < len(t):
            if not b[i]:
                i += 1
                continue
            j = i
            while j + 1 < len(t) and b[j + 1] and t[j + 1] - t[j] <= 3:
                j += 1
            if t[j] - t[i] + 1 >= min_bad_s:
                n += 1
                n_r += bool(r[i:j + 1].any())
                n_u += bool(u[i:j + 1].any())
                runs.add(rid)
            i = j + 1
        ok = h["t"].to_numpy()[h["rtt_ms"].notna().to_numpy()]
        if len(ok) > 1:
            dg = np.diff(ok)
            gaps += int((dg > 15).sum())
            gap_s += int(dg[dg > 15].sum())
    return {"events": n, "events_rtt": n_r, "events_ul": n_u, "runs_with_event": len(runs),
            "ping_gaps_15s": gaps, "ping_gap_s": gap_s}


def cmd_convert(a):
    mp = RAW / f"mapping_{a.subset}.yaml"
    if not mp.exists():
        sys.exit(f"{mp.relative_to(ROOT)} absent : lancez d'abord  python 25_donext.py inspect")
    M = yaml.safe_load(mp.read_text(encoding="utf-8"))["files"]
    if "latency" not in M:
        sys.exit("pas de fichier de latence dans la correspondance : impossible")
    cfg = load_config(a.config)
    req = cfg["requirement"]
    thr_rtt, thr_ul = float(req["rtt_ms"]), req.get("ul_mbps")

    # 1. latence -> RTT par mesure
    ml = M["latency"]
    rtt_cols = ml.get("rtt") or []
    if not rtt_cols:
        sys.exit("aucune colonne de RTT dans mapping (clé files.latency.rtt)")
    lat, kind = load_role(ml, rtt_cols + ([ml["loss"]] if ml.get("loss") else []) + list((ml.get("features") or {}).values()))
    if kind == "none":
        sys.exit("STOP : pas d'horodatage exploitable sur les mesures de latence -> DoNext inutilisable pour HERALD "
                 "(il faut ordonner les mesures dans le temps pour dater une dégradation et un préavis)")
    R = lat[rtt_cols].apply(pd.to_numeric, errors="coerce")
    R = R.where(R > 0)
    lat["rtt_ms"] = R.median(axis=1)
    lost = R.isna().all(axis=1)
    if ml.get("loss"):
        lv = lat[ml["loss"]]
        lnum = pd.to_numeric(lv, errors="coerce")
        name = str(ml["loss"]).lower()
        if re.search(r"success|^ok$", name):
            lost |= (lnum == 0) | lv.astype(str).str.lower().isin(["false", "no", "0"])
        elif re.search(r"loss", name) and lnum.notna().any():
            lost |= lnum >= (100 if lnum.max() > 1 else 1)   # 100 % de pertes
        else:
            lost |= (lnum > 0) | lv.astype(str).str.lower().isin(["true", "yes", "timeout"])
    lat.loc[lost, "rtt_ms"] = np.nan
    lat["lost"] = lost
    if (lat["server"].astype(str).str.len() > 0).any():
        st = lat.groupby("server")["rtt_ms"].agg(["count", "median"]).sort_values("count", ascending=False)
        print("RTT par serveur (modem) : " + "; ".join(f"{k} n={int(r['count']):,} médiane {r['median']:.1f} ms"
                                                     for k, r in st.iterrows()))
    if a.exclude_servers:
        ex = [x.strip() for x in a.exclude_servers.split(",") if x.strip()]
        keep = ~lat["server"].astype(str).isin(ex)
        print(f"serveurs écartés : {', '.join(ex)} ({int((~keep).sum()):,} mesures)")
        lat = lat[keep]
    if a.servers != "all":
        keep = lat["server"].isin([x.strip() for x in a.servers.split(",")])
        print(f"serveurs gardés : {a.servers} ({int(keep.sum()):,} mesures sur {len(lat):,})")
        lat = lat[keep]
    # plusieurs serveurs pingés au même instant -> une valeur : médiane des serveurs ; perdu si tous perdus
    fcol = list((ml.get("features") or {}).values())
    agg = {"rtt_ms": "median", "lost": "all", "lat": "first", "lon": "first", "speed": "first", "bearing": "first",
           "rat": "max"}
    agg.update({c: "first" for c in fcol if c in lat.columns})
    n_rows = len(lat)
    per_t = float(lat.groupby(["mno", "session", "t"]).size().median())
    lat = lat.groupby(["mno", "session", "t"], as_index=False).agg(agg)
    lost = lat["lost"].to_numpy(bool)
    lat.loc[lost, "rtt_ms"] = LOSS_RTT_MS
    print(f"{n_rows:,} pings regroupés en {len(lat):,} instants (un par seconde et par opérateur ; "
          f"{per_t:g} serveur(s) par instant en médiane)")
    print(f"latence : {len(lat):,} mesures, {lost.mean():.2%} perdues (RTT fixé à {LOSS_RTT_MS:g} ms), "
          f"RTT médian {lat['rtt_ms'].median():.1f} ms, ≥ {thr_rtt:g} ms : {(lat['rtt_ms'] >= thr_rtt).mean():.2%}")
    lat_dt = float(lat.groupby(["mno", "session"])["t"].diff().median())
    hold = float(a.rtt_hold if a.rtt_hold is not None else min(5.0, max(1.0, 1.5 * lat_dt)))
    print(f"pas médian des pings {lat_dt:.2f} s -> RTT tenu {hold:.1f} s au plus entre deux pings")
    ses2mno = lat.groupby("session")["mno"].agg(lambda x: x.mode().iloc[0]).to_dict()

    def fix_mno(df, m):                                   # fichier sans colonne d'opérateur : opérateur de la session
        if not m.get("mno"):
            df["mno"] = df["session"].map(ses2mno).fillna("mno")
        return df

    # 2. débit montant (iperf3)
    ul = pd.DataFrame(columns=["mno", "session", "t", "t1", "ul_mbps"])
    if "rate" in M and M["rate"].get("rate"):
        mr = M["rate"]
        extra = [c for c in (mr["rate"], mr.get("direction"), mr.get("protocol"), mr.get("duration"), mr.get("tstart"),
                             mr.get("tend")) if c]
        rt, _ = load_role(mr, extra)
        rt = fix_mno(rt, mr)
        keep = pd.Series(True, index=rt.index)
        if mr.get("direction"):
            d = rt[mr["direction"]].astype(str).str.lower()
            if set(d.unique()) <= {"0", "1", "0.0", "1.0"}:            # sens codé 0/1
                d = d.str.replace(".0", "", regex=False)
                if a.ul_direction == "auto":
                    sub = rt[rt[mr["protocol"]].astype(str).str.lower().str.contains("udp")] if mr.get("protocol") else rt
                    med = pd.to_numeric(sub[mr["rate"]], errors="coerce").groupby(
                        sub[mr["direction"]].astype(str).str.replace(".0", "", regex=False)).median()
                    up = str(med.idxmin())
                    print(f"débit médian par sens : {(med / 1e6).round(1).to_dict()} Mbit/s -> sens montant = « {up} » "
                          f"(le plus faible ; à confirmer dans le README, sinon --ul-direction)")
                else:
                    up = str(a.ul_direction)
                keep &= d == up
            else:
                keep &= d.str.contains(r"up|^ul|tx|send|upload")
        if mr.get("protocol") and rt[mr["protocol"]].astype(str).str.lower().str.contains("udp").any():
            keep &= rt[mr["protocol"]].astype(str).str.lower().str.contains("udp")
        rt = rt[keep].copy()
        rt["ul_mbps"] = to_mbps(rt[mr["rate"]])
        dur = pd.to_numeric(rt[mr["duration"]], errors="coerce") if mr.get("duration") else pd.Series(np.nan, index=rt.index)
        if mr.get("tstart") and mr.get("tend"):
            try:                                                       # pandas >= 2 : formats mêlés
                t_s = pd.to_datetime(rt[mr["tstart"]], errors="coerce", format="mixed")
                t_e = pd.to_datetime(rt[mr["tend"]], errors="coerce", format="mixed")
            except (TypeError, ValueError):
                t_s = pd.to_datetime(rt[mr["tstart"]], errors="coerce")
                t_e = pd.to_datetime(rt[mr["tend"]], errors="coerce")
            dur = (t_e - t_s).dt.total_seconds()
            off = (rt["t"] - (t_s - pd.Timestamp("1970-01-01")).dt.total_seconds()).to_numpy(float)
            off = (off + 1800) % 3600 - 1800                           # le fuseau des chaînes ne compte pas
            is_end = np.nanmedian(np.abs(off - dur.to_numpy(float))) < np.nanmedian(np.abs(off))
            if is_end:
                rt["t"] = rt["t"] - dur.fillna(0.0)
            print(f"durée médiane d'un transfert montant {float(np.nanmedian(dur)):.1f} s ; l'horodatage marque "
                  f"{'la fin' if is_end else 'le début'} du transfert")
        rt["t1"] = rt["t"] + dur.fillna(1.0).clip(0.5, 60.0)
        ul = rt[["mno", "session", "t", "t1", "ul_mbps"]].dropna(subset=["ul_mbps"])
        print(f"débit montant : {len(ul):,} mesures"
              + (f", médiane {ul['ul_mbps'].median():.1f} Mbit/s, ≤ {float(thr_ul):g} Mbit/s : "
                 f"{(ul['ul_mbps'] <= float(thr_ul)).mean():.1%}" if len(ul) and thr_ul is not None else ""))
    else:
        print("débit montant : aucun fichier/colonne reconnu -> exigence sur le RTT seul")

    # 3. caractéristiques radio (fichier cellule, sinon colonnes passives jointes aux pings)
    feats_lat = ml.get("features") or {}
    if len(feats_lat) >= 2 or not ("cell" in M and M["cell"].get("features")):
        cell, fmap = lat.copy(), feats_lat          # DoNext joint les dernières mesures passives à chaque ping
        src = M["latency"]["path"]
    else:
        mc = M["cell"]
        cell, _ = load_role(mc, list(mc["features"].values()))
        cell = fix_mno(cell, mc)
        fmap = mc["features"]
        src = mc["path"]
    for k, c in fmap.items():
        cell[f"x_{k}"] = pd.to_numeric(cell[c], errors="coerce")
    fcols = [f"x_{k}" for k in fmap]
    print(f"caractéristiques radio : {list(fmap)} (depuis {Path(src).name})")
    if not (cell["rat"].astype(str).str.len() > 0).any() and "cell" in M and M["cell"].get("rat"):
        cr, _ = load_role(M["cell"], [])
        cr = fix_mno(cr, M["cell"])
        cell = pd.merge_asof(cell.sort_values("t").drop(columns="rat"), cr[["t", "mno", "session", "rat"]].sort_values("t"),
                             on="t", by=["mno", "session"], direction="backward", tolerance=a.feat_hold)
        cell["rat"] = cell["rat"].fillna("")
    if a.rat == "5g" and not (cell["rat"].astype(str).str.len() > 0).any() and "ss_rsrp" not in fmap:
        sys.exit("STOP : aucune colonne de technologie (RAT) : impossible de vérifier que les passages sont en 5G. "
                 "Indiquez-la dans mapping (clé rat) ou relancez avec --rat all (et ne parlez pas de 5G seule).")

    # 4. grille 1 Hz par morceau de session (coupé sur les trous > gap_s)
    def by_key(df):
        return {k: g.sort_values("t").reset_index(drop=True) for k, g in df.groupby(["mno", "session"], sort=False)}
    CELL, UL, POS = by_key(cell), by_key(ul) if len(ul) else {}, by_key(pd.concat([
        lat[["mno", "session", "t", "lat", "lon"]], cell[["mno", "session", "t", "lat", "lon"]]]).dropna(subset=["lat", "lon"]))

    def window(g, t0, t1):
        if g is None or not len(g):
            return None
        tt = g["t"].to_numpy()
        return g.iloc[np.searchsorted(tt, t0, "left"):np.searchsorted(tt, t1, "right")]

    rows = []
    lat["chunk"] = (lat.groupby(["mno", "session"])["t"].diff() > a.gap_s).groupby([lat["mno"], lat["session"]]).cumsum()
    for (mno, ses, ch), g in lat.groupby(["mno", "session", "chunk"], sort=False):
        t0, t1 = math.floor(g["t"].min()), math.ceil(g["t"].max())
        if t1 - t0 < a.min_pass_s:
            continue
        grid = pd.DataFrame({"t": np.arange(t0, t1 + 1, 1.0)})
        grid["mno"], grid["session"] = mno, f"{ses}c{int(ch)}"
        pos = window(POS.get((mno, ses)), t0 - a.gps_gap_s, t1 + a.gps_gap_s)
        if pos is None or len(pos) < 10:
            continue
        pt = pos["t"].to_numpy()
        for c in ("lat", "lon"):
            grid[c] = np.interp(grid["t"], pt, pos[c].to_numpy())
        k = np.clip(np.searchsorted(pt, grid["t"].to_numpy()), 1, len(pt) - 1)
        gapn = np.minimum(np.abs(pt[k] - grid["t"].to_numpy()), np.abs(pt[k - 1] - grid["t"].to_numpy()))
        grid.loc[gapn > a.gps_gap_s, ["lat", "lon"]] = np.nan
        gr = g[["t", "rtt_ms"]].sort_values("t")
        tr = gr["t"].to_numpy()
        i = np.searchsorted(tr, grid["t"].to_numpy(), "right") - 1
        okr = (i >= 0) & ((grid["t"].to_numpy() - tr[np.maximum(i, 0)]) <= hold)
        grid["rtt_ms"] = np.where(okr, gr["rtt_ms"].to_numpy()[np.maximum(i, 0)], np.nan)
        cs = window(CELL.get((mno, ses)), t0 - a.feat_hold, t1)
        if cs is not None and len(cs):
            tc = cs["t"].to_numpy()
            i = np.searchsorted(tc, grid["t"].to_numpy(), "right") - 1
            okc = (i >= 0) & ((grid["t"].to_numpy() - tc[np.maximum(i, 0)]) <= a.feat_hold)
            for c in fcols:
                grid[c] = np.where(okc, cs[c].to_numpy()[np.maximum(i, 0)], np.nan)
            grid["rat"] = np.where(okc, cs["rat"].astype(str).to_numpy()[np.maximum(i, 0)], "")
        else:
            for c in fcols:
                grid[c] = np.nan
            grid["rat"] = ""
        grid["ul_mbps"] = np.nan
        us = window(UL.get((mno, ses)), t0 - 30, t1)
        if us is not None and len(us):
            st, en, val = np.floor(us["t"].to_numpy()), np.ceil(us["t1"].to_numpy()), us["ul_mbps"].to_numpy()
            i = np.searchsorted(st, grid["t"].to_numpy(), "right") - 1
            oku = (i >= 0) & (grid["t"].to_numpy() <= en[np.maximum(i, 0)])
            grid["ul_mbps"] = np.where(oku, val[np.maximum(i, 0)], np.nan)
        rows.append(grid.dropna(subset=["lat", "lon"]))
    if not rows:
        sys.exit("aucune session exploitable (positions ou temps manquants)")
    d = pd.concat(rows, ignore_index=True)
    labelled = d["rat"].astype(str).str.len() > 0
    filled = float(labelled.mean())
    lab5 = d["rat"].astype(str).str.contains(r"5g|nr|nsa|\bsa\b", case=False, regex=True)
    if filled >= 0.5 or "x_ss_rsrp" not in d:
        is5, known = lab5, labelled
        how = f"colonne de technologie (remplie à {filled:.0%})"
    else:      # NSA : les mesures SS-RSRP n'existent que si la branche NR (EN-DC) est configurée
        is5 = d["x_ss_rsrp"].notna()
        known = d[fcols].notna().any(axis=1)                       # radio mesurée à cette seconde
        how = f"présence de mesures NR SS-RSRP (colonne de technologie remplie à {filled:.0%} seulement)"
        if labelled.sum() >= 50:
            agree = float((is5[labelled] == lab5[labelled]).mean())
            print(f"contrôle sur {int(labelled.sum()):,} secondes étiquetées par la colonne de technologie : SS-RSRP présent "
                  f"{is5[labelled & lab5].mean():.0%} du temps quand l'étiquette dit 5G, {is5[labelled & ~lab5].mean():.0%} "
                  f"quand elle dit 4G -> accord {agree:.0%}")
    print(f"grille 1 Hz : {len(d):,} secondes ; radio mesurée sur {known.mean():.0%} d'entre elles ; part en 5G NSA/SA "
          f"parmi les secondes mesurées : {is5[known].mean():.1%}, selon la {how}")

    # 5. passages : terminus à terminus, itinéraire dominant
    lat0, lon0 = float(d["lat"].mean()), float(d["lon"].mean())
    d["x"], d["y"] = xy(d, lat0, lon0)
    d["pass"] = -1
    for (mno, ses), g in d.groupby(["mno", "session"], sort=False):
        d.loc[g.index, "pass"] = split_passes(g, a.stop_v, a.stop_s, a.reverse_deg, a.gap_s)
    d["run_id"] = d["mno"] + "_" + d["session"] + "_p" + d["pass"].astype(str)
    info = []
    for rid, g in d.groupby("run_id", sort=False):
        mv = np.hypot(np.diff(g["x"]), np.diff(g["y"]))
        length = float(mv[mv < 100].sum())
        a0, b0 = (round(g["x"].iloc[0] / a.grid_m), round(g["y"].iloc[0] / a.grid_m)), \
            (round(g["x"].iloc[-1] / a.grid_m), round(g["y"].iloc[-1] / a.grid_m))
        info.append({"run_id": rid, "len_m": length, "dur_s": float(g["t"].iloc[-1] - g["t"].iloc[0]),
                     "route": "|".join(map(str, sorted([a0, b0]))), "fwd": a0 <= b0,
                     "share5g": float(is5.loc[g.index][known.loc[g.index]].mean()) if known.loc[g.index].any() else 0.0,
                     "radio_known": float(known.loc[g.index].mean()), "mno": g["mno"].iloc[0]})
    I = pd.DataFrame(info)
    I = I[(I["len_m"] >= a.min_len_m) & (I["dur_s"] >= a.min_pass_s)]
    if I.empty:
        sys.exit("aucun passage assez long : réglez --min-len-m / --stop-s / --reverse-deg (voir inspect)")
    top = I["route"].value_counts()
    print("itinéraires les plus parcourus (terminus arrondis à "
          f"{a.grid_m:g} m) : " + "; ".join(f"{k} : {v}" for k, v in top.head(4).items()))
    route = top.index[0]
    J = I[I["route"] == route]
    med = float(J["len_m"].median())
    J = J[(J["len_m"] >= 0.8 * med) & (J["len_m"] <= 1.25 * med)]
    if a.direction == "one":
        J = J[J["fwd"] == J["fwd"].mode().iloc[0]]
    if a.rat == "5g":
        n0 = len(J)
        J = J[J["share5g"] >= a.min_5g]
        print(f"passages en 5G (≥ {a.min_5g:.0%} des secondes où la radio est mesurée) : {len(J)} sur {n0} ; "
              f"radio mesurée sur {J['radio_known'].median():.0%} des secondes d'un passage (médiane)")
    print(f"itinéraire retenu : {med:.0f} m ; {len(J)} passages ({J.groupby('mno').size().to_dict()})")
    if len(J) < a.min_passes:
        print(f"ATTENTION : moins de {a.min_passes} passages : modèle et validation peu fiables")
    d = d[d["run_id"].isin(set(J["run_id"]))].copy()

    feats = [c[2:] for c in fcols]
    d = d.rename(columns={f"x_{k}": k for k in feats})
    cols = ["run_id", "t", "lat", "lon", "rtt_ms", "ul_mbps"] + feats
    summary = {"source": "DoNext (Schippers et al., IEEE TMLCN 2025), CC BY 4.0", "subset": a.subset,
               "time_kind": kind, "ping_step_s": lat_dt, "rtt_hold_s": hold, "route_m": med, "rat_filter": a.rat,
               "direction": a.direction, "features": feats, "share_5g": float(is5.loc[d.index][known.loc[d.index]].mean()),
               "files": {}}
    for mno, g in d.groupby("mno"):
        safe = re.sub(r"[^A-Za-z0-9]+", "", str(mno)) or "mno"
        f = RAW / f"donext_{re.sub(r'[^A-Za-z0-9]+', '', a.subset)}_{safe}.csv"
        g = g.sort_values(["run_id", "t"])
        g[cols].to_csv(f, index=False)
        r, u = g["rtt_ms"].dropna(), g["ul_mbps"].dropna()
        summary["files"][str(f.relative_to(ROOT))] = {
            "passages": int(g["run_id"].nunique()), "points": int(len(g)),
            "rtt_filled_pct": round(100 * float(g["rtt_ms"].notna().mean()), 1),
            "ul_filled_pct": round(100 * float(g["ul_mbps"].notna().mean()), 1),
            "rtt_ge_req_pct": round(100 * float((r >= thr_rtt).mean()), 2) if len(r) else None,
            "ul_le_req_pct": round(100 * float((u <= float(thr_ul)).mean()), 2) if len(u) and thr_ul is not None else None}
        print(f"-> {f.relative_to(ROOT)} : {g['run_id'].nunique()} passages, {len(g):,} s ; RTT présent "
              f"{g['rtt_ms'].notna().mean():.0%}, débit montant présent {g['ul_mbps'].notna().mean():.0%}")
        ev = preview_events(g, thr_rtt, thr_ul, float(req.get("min_bad_s", 1.0)))
        summary["files"][str(f.relative_to(ROOT))].update(ev)
        print(f"   aperçu des dégradations (règle de 21) : {ev['events']} au total, {ev['events_rtt']} par le RTT, "
              f"{ev['events_ul']} par le débit montant, sur {ev['runs_with_event']} passages ; "
              f"trous de pings > 15 s dans les passages : {ev['ping_gaps_15s']} ({ev['ping_gap_s']:,} s)")
    (RAW / "donext_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    cf = ROOT / "config" / "donext.yaml"
    files = sorted(summary["files"])
    if cf.exists() and not a.force_config:
        print(f"{cf.relative_to(ROOT)} existe déjà : non modifiée (--force-config pour la réécrire)")
        return
    cf.write_text(f"""# Traces RÉELLES 5G DoNext ({a.subset}) rejouées dans free5GC (généré par 25_donext.py ; modifiable)
# Source : Schippers et al., « DoNext », IEEE TMLCN 2025 ; TU Dortmund, CC BY 4.0, DOI 10.17877/TUDODATA-2026-T6MYPO
# Tout le reste (exigences, modèle, loi de vitesse, SUMO, politiques) est HÉRITÉ de berlin.yaml : mêmes réglages.
extends: berlin.yaml
project:
  data_dir: data/donext
  results_dir: results/donext
traces:
  files: {json.dumps(files)}
  sep: ","
  columns:
    time: t
    time_format: seconds
    lat: lat
    lon: lon
    run_id: run_id
    rtt_ms: rtt_ms
    ul_mbps: ul_mbps
    features: {json.dumps(feats)}
  run_gap_s: 120
  resample_hz: 1
  reference_run: auto
  max_offroute_m: {a.max_offroute_m:g}
replay:
  runs: 10
""", encoding="utf-8")
    print(f"configuration écrite : {cf.relative_to(ROOT)} (hérite de berlin.yaml)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["inspect", "convert"])
    ap.add_argument("--subset", default="H-Bahn", help="dossier dans data/donext/raw (H-Bahn, Mobile, ...)")
    ap.add_argument("--config", default=str(ROOT / "config" / "berlin.yaml"), help="exigences (les mêmes que Berlin)")
    ap.add_argument("--rows", type=int, default=200000, help="inspect : lignes lues par fichier")
    ap.add_argument("--rat", choices=["5g", "all"], default="5g", help="5g : passages majoritairement en 5G seulement")
    ap.add_argument("--min-5g", type=float, default=0.8)
    ap.add_argument("--direction", choices=["both", "one"], default="both")
    ap.add_argument("--rtt-hold", type=float, help="secondes de tenue du RTT entre deux pings (défaut : 1,5 × pas)")
    ap.add_argument("--feat-hold", type=float, default=5.0)
    ap.add_argument("--gps-gap-s", type=float, default=10.0)
    ap.add_argument("--stop-v", type=float, default=0.5, help="m/s : en dessous, le véhicule est à l'arrêt")
    ap.add_argument("--stop-s", type=float, default=8.0, help="durée minimale d'un arrêt au terminus")
    ap.add_argument("--reverse-deg", type=float, default=120.0, help="changement de cap = demi-tour")
    ap.add_argument("--gap-s", type=float, default=60.0, help="trou de temps qui coupe un passage")
    ap.add_argument("--grid-m", type=float, default=150.0, help="arrondi des terminus pour grouper les itinéraires")
    ap.add_argument("--min-len-m", type=float, default=300.0)
    ap.add_argument("--min-pass-s", type=float, default=60.0)
    ap.add_argument("--min-passes", type=int, default=40)
    ap.add_argument("--max-offroute-m", type=float, default=30.0)
    ap.add_argument("--force-config", action="store_true")
    ap.add_argument("--servers", default="all", help="serveurs pingés gardés, ex. 1.1.1.1,1.0.0.1 (défaut : tous)")
    ap.add_argument("--exclude-servers", default="", help="serveurs pingés écartés, ex. 129.217.211.34")
    ap.add_argument("--ul-direction", default="auto", help="code du sens montant dans la colonne direction (auto, 0 ou 1)")
    ap.add_argument("--device", default=MODEM, help="motif des appareils gardés (défaut : modem Quectel RM5xx)")
    a = ap.parse_args()
    global DEVICE_RE
    DEVICE_RE = a.device
    {"inspect": cmd_inspect, "convert": cmd_convert}[a.action](a)


if __name__ == "__main__":
    main()
