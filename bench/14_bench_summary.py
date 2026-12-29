#!/usr/bin/env python3
"""Banc 14 : bilan des mesures. Une seule horloge (tout tourne sur la machine du banc).

Vérité terrain : l'instant t_d où la liaison passe durablement au-dessus de l'exigence (k sondes
consécutives), lu dans le journal des sondes du moniteur (envoi de chaque sonde, RTT ou perte).

1. Épisodes (10_campaign.sh), par épisode et par source :
   - « emulated » (moniteur à l'UPF, seuil f) : t_alert = arrivée à l'AF après passage par le vrai NEF ;
     delay_ms = t_alert - t_d ; det_delay_ms = détection - franchissement du seuil f ;
     fwd_ms = arrivée AF - détection (rapport du moniteur + NEF + envoi à l'AF) ; nef_ms = arrivée AF - envoi.
   - « reactive_native » : notification LOSS_OF_CONNECTIVITY native (AMF -> NEF -> AF), si elle arrive.
2. Rejeu de traces (11_replay_trace.py) : chaque dégradation du rejeu, préavis livré par chaque source
   (moniteur à chaque seuil, NWDAF), mesuré de bout en bout sur le banc.
3. Maillons mesurés dans les journaux, ajoutés à sbi_pairs.csv (proto « af-log ») :
   QOSMON -> AF (détection -> arrivée, par le NEF) et NWDAF -> AF (arrivée des données -> arrivée de
   l'alerte, calcul du modèle compris), utilisés par 30_compose_notice.py.
Sorties : data/bench/bench_summary.csv, data/bench/bench_replay_notice.csv, results/tables/bench_notice.csv,
results/tables/bench_replay_notice.csv, results/tables/native_check.csv, results/tables/subscription_setup.csv.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from herald.config import ensure_parent, load_config, paths  # noqa: E402


def parse_rfc3339_ns(s):
    """'2026-12-25T10:00:00.123456789Z' -> ns epoch (None si illisible ou témoin de l'an 2000)."""
    if not s or not isinstance(s, str) or s.startswith("2000-"):
        return None
    s = s.strip().replace("Z", "+00:00")
    frac = "0"
    if "." in s:
        main, rest = s.split(".", 1)
        i = 0
        while i < len(rest) and rest[i].isdigit():
            i += 1
        frac, tz = rest[:i], rest[i:]
        s = main + tz
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) * 1_000_000_000 + int((frac + "000000000")[:9])


def read_jsonl(path):
    out = []
    if Path(path).exists():
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def load_probes(path):
    """Journal R/N du moniteur -> DataFrame trié (send_ns, rtt_ms) ; rtt = inf si jamais de réponse."""
    snd, rtt = {}, {}
    session = 0
    for line in open(path, encoding="utf-8"):
        if line.startswith("# début"):
            session += 1
            continue
        p = line.split()
        if len(p) < 3 or p[0] not in ("R", "N"):
            continue
        seq = (session, int(p[2]))
        if p[0] == "R":
            snd[seq] = int(p[1])
            rtt[seq] = float(p[3])
        elif seq not in snd:
            snd[seq] = int(p[1])
    df = pd.DataFrame({"seq": list(snd.keys()), "send_ns": list(snd.values())})
    df["rtt_ms"] = df["seq"].map(rtt).fillna(np.inf)
    return df.sort_values("send_ns").reset_index(drop=True)


def crossings(ts, rtt, thr, k, with_end=False):
    """Traversées durables : k sondes consécutives > thr après un état sain ; fin = k sondes saines.
    Renvoie les débuts, ou des couples (début, fin) avec with_end=True (fin = None si non revenue)."""
    bad = rtt > thr
    out, run_b, run_g, start, inside = [], 0, 0, None, False
    for t, b in zip(ts, bad):
        if b:
            run_g = 0
            if run_b == 0:
                start = t
            run_b += 1
            if run_b == k and not inside:
                out.append([int(start), None])
                inside = True
        else:
            run_b = 0
            run_g += 1
            if inside and run_g == k:
                out[-1][1] = int(t)
                inside = False
    return [tuple(x) for x in out] if with_end else [x[0] for x in out]


def first_crossing(ts, rtt, thr, k):
    c = crossings(ts, rtt, thr, k)
    return c[0] if c else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--since", help="ne garder que les rejeux lancés après cette heure locale, ex. \"2026-12-27 00:00\"")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    k = int(cfg["monitor"]["consecutive"])
    req = float(cfg["requirement"]["rtt_ms"])
    fracs = [float(f) for f in cfg["monitor"]["fractions"]]
    W = float(cfg["notice"]["max_lookback_s"]) * 1e9
    tab_dir = P["tables_dir"]

    if not P["probe_log"].exists():
        sys.exit("pas de journal de sondes : le moniteur (06) doit tourner pendant les mesures")
    pr = load_probes(P["probe_log"])
    ts_all, rtt_all = pr["send_ns"].to_numpy(np.int64), pr["rtt_ms"].to_numpy(float)
    print(f"{len(pr)} sondes, {np.isinf(rtt_all).mean():.1%} sans réponse")

    # --- détections du moniteur et arrivées à l'AF ---------------------------------------
    det, sent = [], {}
    if P["monitor_log"].exists():
        for line in open(P["monitor_log"], encoding="utf-8"):
            p = line.split()
            if len(p) >= 3 and p[0] == "D":
                det.append({"t_detect_ns": int(p[1]), "fraction": float(p[2])})
            elif len(p) >= 5 and p[0] == "S":
                sent[(int(p[1]), float(p[2]))] = (int(p[3]), p[4])
    det = pd.DataFrame(det, columns=["t_detect_ns", "fraction"])
    af = read_jsonl(P["af_log"])
    arr_mon, arr_nwdaf, arr_native = {}, {}, []
    for r in af:
        path, t = r.get("path", ""), int(r["t_recv_ns"])
        body = r.get("body") or {}
        reps = body.get("monitoringEventReports") or [{}]
        ev = parse_rfc3339_ns(reps[0].get("eventTime")) if isinstance(reps[0], dict) else None
        if path.startswith("/notify/mon-") and ev is not None:
            arr_mon.setdefault((ev, float(path.rsplit("-", 1)[1])), t)
        elif path == "/notify/nwdaf" and ev is not None:
            arr_nwdaf.setdefault(ev, t)
        elif path == "/notify/nwdaf-direct":
            en = (body.get("eventNotifications") or [{}])[0]
            ev2 = parse_rfc3339_ns(en.get("timeStampGen"))
            if ev2 is not None:
                arr_nwdaf.setdefault(ev2, t)
        elif path == "/notify/native" and (ev is not None or not body):
            arr_native.append(t)
    arr_native = np.sort(np.asarray(arr_native, dtype=np.int64))
    if not det.empty:
        det["t_alert_ns"] = [arr_mon.get((int(t), f), np.nan) for t, f in zip(det["t_detect_ns"], det["fraction"])]
        det["t_send_ns"] = [sent.get((int(t), f), (np.nan, ""))[0] for t, f in zip(det["t_detect_ns"], det["fraction"])]
        det["http"] = [sent.get((int(t), f), (np.nan, ""))[1] for t, f in zip(det["t_detect_ns"], det["fraction"])]
        lost = det["t_alert_ns"].isna().mean()
        print(f"{len(det)} détections du moniteur ; {lost:.1%} jamais arrivées à l'AF")
    nw = pd.DataFrame(read_jsonl(P["nwdaf_log"]))
    if not nw.empty:
        nw["t_alert_ns"] = nw["t_alarm_ns"].map(lambda t: arr_nwdaf.get(int(t), np.nan))
        print(f"{len(nw)} alertes NWDAF ; {nw['t_alert_ns'].isna().mean():.1%} jamais arrivées à l'AF")

    # --- 1. épisodes ---------------------------------------------------------------------------
    rows, skipped = [], 0
    if P["episodes"].exists():
        eps = pd.read_csv(P["episodes"])
        for _, e in eps.iterrows():
            lo, hi = int(e["t_apply_ns"]), int(e["t_end_ns"])
            i0, i1 = np.searchsorted(ts_all, lo), np.searchsorted(ts_all, hi)
            ts, rtt = ts_all[i0:i1], rtt_all[i0:i1]
            t_d = first_crossing(ts, rtt, req, k)
            if t_d is None:
                skipped += 1
                continue
            base = {"episode_id": int(e["episode_id"]), "load": e["load"], "profile": e["profile"], "t_d_ns": t_d}
            win_hi = hi + int(5e9)       # une alerte peut arriver juste après la fin de l'épisode
            for f in fracs:
                t_g = first_crossing(ts, rtt, f * req, k)
                d = det[(np.isclose(det["fraction"], f)) & (det["t_detect_ns"] >= lo) & (det["t_detect_ns"] <= win_hi)] \
                    if not det.empty else det
                if d.empty:
                    continue
                d = d.sort_values("t_detect_ns").iloc[0]
                t_al = d["t_alert_ns"]
                rows.append({**base, "source": "emulated", "fraction": f, "mode": "nef-real",
                             "t_detect_ns": int(d["t_detect_ns"]),
                             "t_alert_ns": t_al, "delay_ms": (t_al - t_d) / 1e6 if pd.notna(t_al) else np.nan,
                             "det_delay_ms": (d["t_detect_ns"] - t_g) / 1e6 if t_g is not None else np.nan,
                             "fwd_ms": (t_al - d["t_detect_ns"]) / 1e6 if pd.notna(t_al) else np.nan,
                             "nef_ms": (t_al - d["t_send_ns"]) / 1e6 if pd.notna(t_al) and pd.notna(d["t_send_ns"]) else np.nan,
                             "delivered": bool(pd.notna(t_al))})
            j0, j1 = np.searchsorted(arr_native, lo), np.searchsorted(arr_native, win_hi)
            if j1 > j0:
                t_n = int(arr_native[j0])
                rows.append({**base, "source": "reactive_native", "fraction": np.nan, "mode": "native",
                             "t_detect_ns": np.nan, "t_alert_ns": t_n, "delay_ms": (t_n - t_d) / 1e6,
                             "det_delay_ms": np.nan, "fwd_ms": np.nan, "nef_ms": np.nan, "delivered": True})
        df = pd.DataFrame(rows)
        df.to_csv(ensure_parent(P["bench_summary"]), index=False)
        print(f"\n{len(eps)} épisodes, {skipped} sans franchissement de l'exigence (ignorés) -> {P['bench_summary']}")
        if not df.empty:
            df["notice_ms"] = -df["delay_ms"]
            tab = (df.groupby(["source", "fraction", "load", "profile"], dropna=False)
                   .agg(n=("episode_id", "size"), delivered=("delivered", "mean"),
                        notice_median_ms=("notice_ms", "median"),
                        notice_p05_ms=("notice_ms", lambda x: x.quantile(0.05)),
                        det_median_ms=("det_delay_ms", "median"),
                        fwd_median_ms=("fwd_ms", "median"), fwd_p95_ms=("fwd_ms", lambda x: x.quantile(0.95)),
                        nef_median_ms=("nef_ms", "median"), nef_p95_ms=("nef_ms", lambda x: x.quantile(0.95)))
                   .reset_index())
            tab.to_csv(ensure_parent(tab_dir / "bench_notice.csv"), index=False)
            print("\nPréavis mesuré sur le banc (ms ; négatif = alerte après la dégradation) :")
            print(tab.to_string(index=False))
        loss_eps = eps[eps["profile"] == "loss"]
        n_nat_loss = 0
        for _, e in loss_eps.iterrows():
            lo, hi = int(e["t_apply_ns"]), int(e["t_end_ns"]) + int(30e9)
            n_nat_loss += int(((arr_native >= lo) & (arr_native <= hi)).any())
    else:
        loss_eps, n_nat_loss = pd.DataFrame(), 0
        print("pas d'épisodes (10_campaign.sh non lancé)")

    # --- contrôle de l'alerte native ------------------------------------------------------------
    nat_rows = [{"test": "perte GTP-U 100 % (épisodes « loss »)", "essais": len(loss_eps),
                 "avec_notification_native": n_nat_loss}]
    if P["native_check"].exists():
        nc = pd.read_csv(P["native_check"])
        nat_rows.append({"test": "UE arrêté (12_native_check.sh)", "essais": len(nc),
                         "avec_notification_native": int((nc["n_native"] > 0).sum())})
    nat = pd.DataFrame(nat_rows)
    nat.to_csv(ensure_parent(tab_dir / "native_check.csv"), index=False)
    print("\nAlerte native LOSS_OF_CONNECTIVITY (AMF -> NEF -> AF) :")
    print(nat.to_string(index=False))

    # --- délai d'abonnement (AF -> NEF -> UDM -> AMF), mesure réelle -------------------------------
    subs = pd.DataFrame(read_jsonl(P["subscriptions"]))
    if not subs.empty:
        ok = subs[subs["http_code"].isin([200, 201])]
        st = pd.DataFrame([{"n": len(ok), "median_ms": ok["time_s"].median() * 1000,
                            "p95_ms": ok["time_s"].quantile(0.95) * 1000, "max_ms": ok["time_s"].max() * 1000}])
        st.to_csv(ensure_parent(tab_dir / "subscription_setup.csv"), index=False)
        print("\nCréation d'abonnement Monitoring Event (AF -> NEF -> UDM -> AMF) :")
        print(st.to_string(index=False))

    # --- 2. rejeu de traces -----------------------------------------------------------------------
    # Deux définitions des dégradations du rejeu :
    #  « trace »     : les MÊMES dégradations que le modèle et SUMO (21 : RTT >= exigence OU débit montant
    #                  <= exigence, pendant >= min_bad_s), datées à l'instant où le banc les rejoue
    #                  (replay_steps.jsonl) -> fichier principal, utilisé par 30, 41 --notice bench, 60, 63, 70 ;
    #  « probe_rtt » : l'ancienne définition (k sondes ping > requirement.rtt_ms) -> fichier « _probe », pour comparer.
    if P["replay_runs"].exists():
        runs = pd.read_csv(P["replay_runs"])
        alerts = {}
        if not det.empty:
            for f in fracs:
                v = det.loc[np.isclose(det["fraction"], f), "t_alert_ns"].dropna().to_numpy(np.int64)
                alerts[("guard" if f < 1 else "reactive_bench", f)] = np.sort(v)
        if not nw.empty:
            th = float(nw["theta"].dropna().iloc[0]) if "theta" in nw and nw["theta"].notna().any() else float("nan")
            alerts[("predictive_bench", th)] = np.sort(nw["t_alert_ns"].dropna().to_numpy(np.int64))
        req_all = cfg["requirement"]
        ev_gt = pd.read_parquet(P["events"]) if P["events"].exists() else pd.DataFrame()
        smp = (pd.read_parquet(P["samples"], columns=["run_id", "t", "s", "rtt_ms", "ul_mbps"])
               if P["samples"].exists() else pd.DataFrame())
        steps = pd.DataFrame(read_jsonl(P["bench_dir"] / "replay_steps.jsonl"))
        if ev_gt.empty:
            print("ATTENTION : data/.../events.parquet absent : seule l'ancienne définition (ping) est calculée")

        def wall_of(r):
            """Instant (ns, horloge du banc) où le banc rejoue l'instant t de la trace, pour ce passage."""
            lo, hi, t_tr0 = int(r["t_start_ns"]), int(r["t_end_ns"]), float(r["t_trace0"])
            if not steps.empty and {"run_id", "t_trace", "t_apply_ns"} <= set(steps.columns):
                s = steps[(steps["run_id"].astype(float) == float(r["run_id"]))
                          & (steps["t_apply_ns"] >= lo) & (steps["t_apply_ns"] <= hi)].sort_values("t_trace")
                if len(s) >= 2:
                    tt, ta = s["t_trace"].to_numpy(float), s["t_apply_ns"].to_numpy(float)

                    def f(t, tt=tt, ta=ta):
                        if t <= tt[0]:
                            return int(ta[0] + (t - tt[0]) * 1e9)
                        if t >= tt[-1]:
                            return int(ta[-1] + (t - tt[-1]) * 1e9)
                        return int(np.interp(t, tt, ta))
                    return f
            return lambda t: int(lo + (float(t) - t_tr0) * 1e9)

        def cause_of(rid, t_d, t_e):
            if smp.empty:
                return "?"
            g = smp[(smp["run_id"] == rid) & (smp["t"] >= t_d) & (smp["t"] < t_e)]
            r_bad = req_all.get("rtt_ms") is not None and (g["rtt_ms"] >= float(req_all["rtt_ms"])).any()
            u_bad = req_all.get("ul_mbps") is not None and (g["ul_mbps"] <= float(req_all["ul_mbps"])).any()
            return "rtt+ul" if r_bad and u_bad else "rtt" if r_bad else "ul" if u_bad else "?"

        def notice_rows(evlist, rid, lo, hi, edef):
            out, prev_end = [], lo
            for t_d, t_e, eid, cause in evlist:
                lo_win = max(t_d - W, prev_end)      # pas d'alerte héritée de la dégradation précédente
                prev_end = t_e if t_e is not None else hi
                for (src, prm), arr in alerts.items():
                    win = arr[(arr >= lo_win) & (arr <= t_d + int(10e9))]
                    out.append({"event_def": edef, "run_id": rid, "event_id": eid, "cause": cause, "t_d_ns": t_d,
                                "source": src, "param": prm,
                                "notice_s": (t_d - int(win.min())) / 1e9 if len(win) else np.nan})
            return out

        since_ns = (int(pd.Timestamp(a.since).tz_localize(datetime.now().astimezone().tzinfo).value)
                    if a.since else 0)
        rows_tr, rows_pr, fa_rows, km_tot, kept, dropped = [], [], [], 0.0, [], []
        for _, r in runs.iterrows():
            rid, lo, hi = int(r["run_id"]), int(r["t_start_ns"]), int(r["t_end_ns"])
            when = datetime.fromtimestamp(lo / 1e9).strftime("%d/%m %H:%M")
            if lo < since_ns:
                dropped.append(f"{rid} ({when}, avant --since)")
                continue
            # un rejeu ne compte que si le NWDAF a bien reçu les données (ex. : pas pendant le conflit de port 9100)
            if not steps.empty and "nwdaf_http" in steps.columns:
                st_r = steps[(steps["run_id"].astype(float) == float(rid))
                             & (steps["t_apply_ns"] >= lo) & (steps["t_apply_ns"] <= hi)]
                ok = st_r["nwdaf_http"].isin([200, 202]).mean() if len(st_r) else 0.0
                if ok < 0.9:
                    dropped.append(f"{rid} ({when}, NWDAF a accepté {ok:.0%} des données)")
                    continue
            kept.append(f"{rid} ({when})")
            # ancienne définition : franchissements du ping
            i0, i1 = np.searchsorted(ts_all, lo), np.searchsorted(ts_all, hi)
            pr_ev = [(t_d, t_e, None, "ping") for t_d, t_e in crossings(ts_all[i0:i1], rtt_all[i0:i1], req, k,
                                                                          with_end=True)]
            rows_pr += notice_rows(pr_ev, rid, lo, hi, "probe_rtt")
            if ev_gt.empty:
                continue
            wall = wall_of(r)
            e = ev_gt[ev_gt["run_id"] == rid].sort_values("t_d")
            tr_ev = []
            for _, x in e.iterrows():
                t_d, t_e = wall(float(x["t_d"])), wall(float(x["t_end"]))
                if lo <= t_d <= hi:
                    tr_ev.append((t_d, t_e, int(x["event_id"]), cause_of(rid, float(x["t_d"]), float(x["t_end"]))))
            rows_tr += notice_rows(tr_ev, rid, lo, hi, "trace")
            # fausse alerte : alerte du passage qui ne tombe dans aucune fenêtre [début - W, fin] d'une dégradation
            g = smp[smp["run_id"] == rid] if not smp.empty else pd.DataFrame()
            km = float((g["s"].max() - g["s"].min()) / 1000.0) if len(g) else np.nan
            km_tot += km if np.isfinite(km) else 0.0
            wins = [(x[0] - W, x[1] if x[1] is not None else hi) for x in tr_ev]
            for (src, prm), arr in alerts.items():
                a_in = arr[(arr >= lo) & (arr <= hi)]
                n_false = int(sum(1 for a_ in a_in if not any(w0 <= a_ <= w1 for w0, w1 in wins)))
                fa_rows.append({"run_id": rid, "source": src, "param": prm, "n_false": n_false, "km": km})

        print(f"\nRejeux retenus : {len(kept)} — {', '.join(kept) if kept else 'aucun'}")
        if dropped:
            print(f"Rejeux écartés : {len(dropped)} — {', '.join(dropped)}")

        def summary(rp):
            return (rp.groupby(["source", "param"])["notice_s"]
                    .agg(n="size", warned=lambda x: x.notna().mean(), median="median",
                         p05=lambda x: x.quantile(0.05), positive=lambda x: (x > 0).mean()).reset_index())

        rp_pr = pd.DataFrame(rows_pr)
        rp_pr.to_csv(ensure_parent(P["bench_dir"] / "bench_replay_notice_probe.csv"), index=False)
        if not rp_pr.empty:
            rt_pr = summary(rp_pr)
            rt_pr.to_csv(ensure_parent(tab_dir / "bench_replay_notice_probe.csv"), index=False)
            print(f"\nRejeu, ANCIENNE définition (ping > {req:g} ms) : {len(rp_pr) // max(len(alerts), 1)} dégradation(s)")
            print(rt_pr.to_string(index=False))
        rp_tr = pd.DataFrame(rows_tr)
        rp_main = rp_tr if not rp_tr.empty else rp_pr
        rp_main.to_csv(ensure_parent(P["bench_replay"]), index=False)
        if not rp_tr.empty:
            rt = summary(rp_tr)
            rt.to_csv(ensure_parent(tab_dir / "bench_replay_notice.csv"), index=False)
            n_ev = rp_tr["event_id"].nunique()
            print(f"\nRejeu, définition ALIGNÉE sur le modèle (RTT ≥ {req_all.get('rtt_ms')} ms ou montant ≤ "
                  f"{req_all.get('ul_mbps')} Mbit/s) : {n_ev} dégradation(s), {len(kept)} rejeu(x)")
            print(rt.to_string(index=False))
            by_cause = (rp_tr.groupby(["source", "param", "cause"])["notice_s"]
                        .agg(n="size", warned=lambda x: x.notna().mean(), median="median",
                             positive=lambda x: (x > 0).mean()).reset_index())
            by_cause.to_csv(ensure_parent(tab_dir / "bench_replay_notice_by_cause.csv"), index=False)
            print("\npar cause de la dégradation :")
            print(by_cause.to_string(index=False))
            fa = pd.DataFrame(fa_rows).groupby(["source", "param"]).agg(n_false=("n_false", "sum"),
                                                                        km=("km", "sum")).reset_index()
            fa["per_km"] = fa["n_false"] / fa["km"].where(fa["km"] > 0)
            fa.to_csv(ensure_parent(P["bench_dir"] / "bench_replay_fa.csv"), index=False)
            print("\nfausses alertes pendant le rejeu (hors de toute fenêtre [début - W, fin] d'une dégradation) :")
            print(fa.to_string(index=False))
        elif not rp_pr.empty:
            rp_pr.pipe(summary).to_csv(ensure_parent(tab_dir / "bench_replay_notice.csv"), index=False)

    # --- 3. maillons mesurés dans les journaux -> sbi_pairs.csv ------------------------------------
    hop_rows = []
    if not det.empty:
        d = det.dropna(subset=["t_alert_ns"])
        hop_rows += [{"proto": "af-log", "src_name": "QOSMON", "dst_name": "AF",
                      "latency_ms": (r.t_alert_ns - r.t_detect_ns) / 1e6} for r in d.itertuples()]
    if not nw.empty:
        d = nw.dropna(subset=["t_alert_ns"])
        start = "t_in_ns" if "t_in_ns" in d else "t_alarm_ns"      # inclut le calcul du modèle dans le NWDAF
        hop_rows += [{"proto": "af-log", "src_name": "NWDAF", "dst_name": "AF",
                      "latency_ms": (r.t_alert_ns - getattr(r, start)) / 1e6} for r in d.itertuples()]
    sp = pd.read_csv(P["sbi_pairs"]) if P["sbi_pairs"].exists() else pd.DataFrame(columns=["proto"])
    sp = sp[sp["proto"] != "af-log"]
    sp = pd.concat([sp, pd.DataFrame(hop_rows)], ignore_index=True)
    sp.to_csv(ensure_parent(P["sbi_pairs"]), index=False)
    if hop_rows:
        h = pd.DataFrame(hop_rows).groupby(["src_name", "dst_name"])["latency_ms"].agg(
            n="size", median="median", p95=lambda x: x.quantile(0.95))
        print("\nMaillons mesurés de bout en bout (ajoutés à sbi_pairs.csv) :")
        print(h.to_string())


if __name__ == "__main__":
    main()
