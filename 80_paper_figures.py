#!/usr/bin/env python3
"""Étape 80 : figures et tableaux du papier (IEEE, une colonne = 3,5 in), à partir des résultats déjà calculés.
Ne lance aucune simulation. Chaque figure est écrite en PDF (vectoriel, pour LaTeX) et en PNG 300 dpi.
Pas de titre dans les figures : la légende va dans \\caption{} du papier.

  python 80_paper_figures.py --config config/berlin.yaml
  python 80_paper_figures.py --config config/berlin.yaml --bench3 rwon_bm1_herald --traj rwon_bm1

Figures (results/.../figures/paper/) :
  fig1_notice_cdf     préavis livré par chaque chemin d'alerte, mesuré sur free5GC (rejeu des traces)
  fig2_chain_latency  délai moniteur -> NEF -> AF selon la charge du NEF (médiane, p5-p95)
  fig3_predictor      5 modèles : dégradations annoncées >= préavis minimal, validation et test
  fig4_scenarios      scénarios SUMO : exposition et temps de tour (moyenne, IC 95 % sur les graines)
  fig5_iso            sécurité à efficacité égale : B0, règle de latence, NEF + IA, loi HERALD
  fig6_spacetime      trajectoires : NEF standard, NEF + IA, NEF + IA + HERALD (64 --avec-herald)
Tableaux LaTeX (results/.../tables/paper/) : tab_scenarios.tex, tab_predictor.tex, tab_notice.tex
"""
import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from scipy import stats  # noqa: E402

from herald.config import load_config, paths  # noqa: E402
from herald.predictor import min_lead_s  # noqa: E402

COL, DCOL = 3.5, 7.16          # largeurs IEEE (in)
SHOW_SPREAD = False            # trait fin d'incertitude aux points mesurés (False : courbes seules)
# palette Okabe-Ito (lisible par les daltoniens, et en niveaux de gris avec les marqueurs)
C = {"none": "#9E9E9E", "std": "#474747", "lat": "#FF9500", "ai": "#0C5DA5", "herald": "#FF2C00",
     "slow": "#845B97", "guard": "#00B945", "guard2": "#845B97"}
POL = {"S0_aucune_alerte": ("No NEF", C["none"], "s"), "B0_full": ("Standard NEF", C["std"], "o"),
       "B1_prudent": ("Always slow", C["slow"], "v"), "B2_latency": ("Latency speed rule", C["lat"], "^"),
       "B5_nef_ia": ("NEF + AI", C["ai"], "D"), "B5g_nef_ia_garde": ("NEF + AI + monitor", C["ai"], "d"),
       "B6_herald_ia": ("NEF + AI + HERALD", C["herald"], "P"),
       "B6r_herald_sans_ia": ("HERALD without AI", C["guard"], "s"),
       "B6u_herald_uniforme": ("HERALD, uniform budget", C["slow"], "^")}
MODEL = {"lightgbm": "LightGBM", "xgboost": "XGBoost", "catboost": "CatBoost", "hgb": "HistGB", "gbm": "GBM"}


def style():
    plt.rcParams.update({
        "font.family": "serif", "font.serif": ["Times New Roman", "Times", "Nimbus Roman", "TeX Gyre Termes",
                                               "DejaVu Serif"],
        "mathtext.fontset": "stix", "font.size": 8, "axes.labelsize": 8, "axes.titlesize": 8,
        "legend.fontsize": 7, "xtick.labelsize": 7, "ytick.labelsize": 7, "axes.linewidth": 0.6,
        "lines.linewidth": 1.4, "lines.markersize": 4, "lines.solid_capstyle": "round", "grid.linewidth": 0.4, "grid.alpha": 0.35,
        "xtick.major.width": 0.6, "ytick.major.width": 0.6, "legend.frameon": False,
        "savefig.bbox": "tight", "savefig.pad_inches": 0.02, "pdf.fonttype": 42, "ps.fonttype": 42})


def save(fig, out, name):
    out.mkdir(parents=True, exist_ok=True)
    fig.savefig(out / f"{name}.pdf")
    fig.savefig(out / f"{name}.png", dpi=300)
    plt.close(fig)
    print(f"  {name}.pdf / .png")


def ci(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 2:
        return (x.mean() if len(x) else np.nan), np.nan
    return x.mean(), stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x))


def smooth(x, y, n=200):
    """Courbe lisse passant par les points mesurés (PCHIP : monotone par morceaux, pas d'oscillation)."""
    from scipy.interpolate import PchipInterpolator
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 3:
        return x, y
    o = np.argsort(x)
    x, y = x[o], y[o]
    ux = np.unique(x)
    uy = np.array([y[x == v].mean() for v in ux])
    if len(ux) < 3:
        return ux, uy
    xs = np.linspace(ux[0], ux[-1], n)
    return xs, PchipInterpolator(ux, uy)(xs)


def smooth_path(x, y, n=200):
    """Chemin lisse passant par les points dans l'ordre donné (celui du paramètre de réglage) :
    x et y sont interpolés séparément en fonction du rang (PCHIP), donc aucune oscillation ni retour en arrière."""
    from scipy.interpolate import PchipInterpolator
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 3:
        return x, y
    t = np.arange(len(x), dtype=float)
    ts = np.linspace(0, t[-1], n)
    return PchipInterpolator(t, x)(ts), PchipInterpolator(t, y)(ts)


def ecdf_with_misses(v, x):
    """Part des dégradations averties au moins x s à l'avance (les non averties ne comptent jamais)."""
    v = np.asarray(v, float)
    n = len(v)
    w = np.sort(v[np.isfinite(v)])
    return np.array([(w >= xi).sum() / n for xi in x]) if n else np.zeros_like(x)


# ------------------------------------------------------------------------------------------------
def fig1(P, need, out, tdir):
    p = P["bench_replay"]
    if not p.exists():
        print("  fig1 : pas de préavis du banc (rejeu + 14), sautée")
        return
    rp = pd.read_csv(p)
    if "event_def" in rp:
        rp = rp[rp["event_def"] == "trace"]
    series = [("reactive_bench", 1.0, "QoS monitor, threshold = req.", C["std"], "-"),
              ("guard", 0.8, "QoS monitor, guard 0.8", C["slow"], "-"),
              ("guard", 0.6, "QoS monitor, guard 0.6", C["guard"], "-"),
              ("predictive_bench", None, "NWDAF analytics (AI)", C["ai"], "-")]
    n_ev = rp["event_id"].nunique() if "event_id" in rp else len(rp)
    curves, rows = [], []
    for src, prm, lab, col, ls in series:
        g = rp[rp["source"] == src]
        if prm is not None:
            g = g[np.isclose(g["param"], prm)]
        elif len(g) and "param" in g:
            g = g[np.isclose(g["param"], g["param"].mode().iloc[0])]   # un seul θ (le plus récent rejeu)
        if g.empty:
            continue
        v = g.groupby("event_id")["notice_s"].median() if "event_id" in g else g["notice_s"]
        curves.append((v, lab, col, ls))
        rows.append({"path": lab, "events": len(v), "warned": np.isfinite(v).mean(),
                     "positive": (v > 0).mean(), "useful": (v >= need).mean(),
                     "median_s": np.nanmedian(v) if np.isfinite(v).any() else np.nan})
    if not curves:
        print("  fig1 : aucune source dans le rejeu, sautée")
        return
    vmax = max([float(np.nanmax(v)) for v, *_ in curves if np.isfinite(v).any()] + [need])
    xmax = float(min(30, max(10, np.ceil(vmax + 1))))
    x = np.linspace(-3, xmax, 1200)
    fig, ax = plt.subplots(figsize=(COL, 2.1))
    ytop = 0.0
    for v, lab, col, ls in curves:
        y = 100 * ecdf_with_misses(v, x)
        ytop = max(ytop, float(y[0]))
        ax.plot(x, y, color=col, ls=ls, label=lab, drawstyle="steps-post")
    ax.plot([], [], " ", label="Native loss of connectivity: never")
    ax.axvline(0, color="0.75", lw=0.5, zorder=0)
    ax.axvline(need, color="0.35", lw=0.6, ls=":", zorder=0)
    top = float(min(100, 10 * np.ceil((ytop + 8) / 10)))
    ax.text(need + 0.15, 0.97 * top, f"min. useful\nnotice ({need:.1f} s)", va="top", ha="left",
            fontsize=6.5, color="0.3")
    ax.set_xlabel("Notice $x$ delivered before the degradation (s)")
    ax.set_ylabel("Warned $\\geq x$ s ahead (%)")
    ax.set_xlim(-3, xmax)
    ax.set_ylim(0, top)
    ax.grid(True)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, handlelength=2.0, borderaxespad=0.1,
              labelspacing=0.25, columnspacing=1.0)
    save(fig, out, "fig1_notice_cdf")
    t = pd.DataFrame(rows)
    tex = ["\\begin{tabular}{lrrrr}", "\\toprule",
           f"Alert path & Warned & Notice $>0$ & Notice $\\geq {need:.1f}$\\,s & Median (s) \\\\", "\\midrule"]
    for _, r in t.iterrows():
        tex.append(f"{r['path']} & {100 * r['warned']:.0f}\\% & {100 * r['positive']:.0f}\\% & "
                   f"{100 * r['useful']:.0f}\\% & {r['median_s']:.2f} \\\\")
    tex += ["Native \\texttt{LOSS\\_OF\\_CONNECTIVITY} & 0\\% & -- & -- & -- \\\\", "\\bottomrule",
            "\\end{tabular}", f"% {n_ev} replayed degradations"]
    (tdir / "tab_notice.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")


def fig2(P, out):
    p = P["bench_summary"]
    if not p.exists():
        print("  fig2 : bench_summary.csv absent, sautée")
        return
    b = pd.read_csv(p)
    b = b[(b["source"] == "emulated") & b["fwd_ms"].notna()]
    order = [l for l in ["idle", "nef_50rps", "nef_200rps", "nef_500rps"] if l in set(b["load"])]
    lab = {"idle": "0", "nef_50rps": "50", "nef_200rps": "200", "nef_500rps": "500"}
    xs = np.arange(len(order), dtype=float)
    fig, ax = plt.subplots(figsize=(COL, 2.0))
    top = 0.0
    for col, name, color in (("fwd_ms", "Monitor $\\rightarrow$ NEF $\\rightarrow$ AF", C["ai"]),
                             ("nef_ms", "Within the NEF", C["herald"])):
        med = np.array([b.loc[b["load"] == l, col].median() for l in order])
        lo = np.array([b.loc[b["load"] == l, col].quantile(0.05) for l in order])
        hi = np.array([b.loc[b["load"] == l, col].quantile(0.95) for l in order])
        top = max(top, float(np.nanmax(hi)))
        xm, ym = smooth(xs, med)
        _, yl = smooth(xs, lo)
        _, yh = smooth(xs, hi)
        if SHOW_SPREAD:
            ax.errorbar(xs, med, yerr=[med - lo, hi - med], fmt="none", ecolor=color, elinewidth=0.7,
                        alpha=0.55, capsize=0, zorder=2)
        ax.plot(xm, ym, color=color, label=f"{name} (median, 5–95th pct.)" if SHOW_SPREAD else name)
        ax.plot(xs, med, "o", color=color, ms=2.6, zorder=3)
    ax.set_xticks(xs, [lab[l] for l in order])
    ax.set_xlim(-0.15, len(order) - 0.85)
    ax.set_xlabel("Background load on the NEF (requests/s)")
    ax.set_ylabel("Delay (ms)")
    ax.set_ylim(0, 5 * np.ceil(top * 1.08 / 5))
    ax.grid(True, axis="y")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=1, borderaxespad=0.1)
    save(fig, out, "fig2_chain_latency")


def fig3(P, out, tdir, need):
    p = P["tables_dir"] / "model_selection.csv"
    if not p.exists():
        print("  fig3 : model_selection.csv absent, sautée")
        return
    s = pd.read_csv(p)
    win = s.loc[s["recall_at_budget"].idxmax(), "model"]
    xs = np.arange(len(s))
    w = 0.38
    fig, ax = plt.subplots(figsize=(COL, 1.9))
    ax.bar(xs - w / 2, 100 * s["recall_at_budget"], w, color=C["ai"], label="Validation")
    if "recall_test" in s:
        ax.bar(xs + w / 2, 100 * s["recall_test"], w, color=C["lat"], label="Test")
    ax.set_xticks(xs, [MODEL.get(m, m) + (r"$^\star$" if m == win else "") for m in s["model"]])
    ax.set_ylabel(f"Warned $\\geq$ {need:.1f} s (%)")
    for i, r in s.iterrows():
        for dx, c in ((-w / 2, "recall_at_budget"), (w / 2, "recall_test")):
            if c in s and np.isfinite(r[c]):
                ax.text(xs[i] + dx, 100 * r[c] + 0.6, f"{100 * r[c]:.0f}", ha="center", va="bottom", fontsize=6)
    ax.set_ylim(0, max(10, float(100 * s[["recall_at_budget"]].max().max()) * 1.3))
    ax.grid(True, axis="y")
    ax.legend(loc="upper right", ncol=2)
    save(fig, out, "fig3_predictor")
    tex = ["\\begin{tabular}{lrrrrrr}", "\\toprule",
           "Model & PR-AUC & $\\theta^\\star$ & Val. & Test & Lead (s) & FA/km \\\\", "\\midrule"]
    for _, r in s.iterrows():
        nm = MODEL.get(r["model"], r["model"]) + ("$^\\star$" if r["model"] == win else "")
        tex.append(f"{nm} & {r['pr_auc']:.2f} & {r['theta_at_budget']:.2f} & {100 * r['recall_at_budget']:.0f}\\% & "
                   f"{100 * r.get('recall_test', np.nan):.0f}\\% & {r.get('lead_median_test_s', np.nan):.1f} & "
                   f"{r.get('fa_per_km_test', np.nan):.2f} \\\\")
    tex += ["\\bottomrule", "\\end{tabular}"]
    (tdir / "tab_predictor.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")


def fig4(P, out, tdir, tag, cfg):
    d = Path(P["results"]) / f"bench3_{tag}"
    rows = [json.load(open(f, encoding="utf-8")) for f in sorted(d.glob("*.json"))]
    if not rows:
        print(f"  fig4 : {d} vide, sautée")
        return
    b = pd.DataFrame(rows)
    pols = [p for p in ["S0_aucune_alerte", "B0_full", "B5_nef_ia", "B5g_nef_ia_garde", "B6_herald_ia"]
            if p in set(b["policy"])]
    lap0 = b[b["policy"] == "B0_full"].set_index("seed")["mean_lap_s"] if "B0_full" in pols else None
    stats_ = []
    for p in pols:
        g = b[b["policy"] == p]
        e, de = ci(100 * g["exposure"])
        l, dl = ci(g["mean_lap_s"])
        if lap0 is not None:   # surcoût APPARIÉ par graine, en % du NEF standard
            o, do = ci(100 * (g["mean_lap_s"].to_numpy() - g["seed"].map(lap0).to_numpy())
                       / g["seed"].map(lap0).to_numpy())
        else:
            o, do = np.nan, np.nan
        stats_.append((p, e, de, l, dl, len(g), ci(g["unsafe_per_100km"])[0], o, do))
    fig, axs = plt.subplots(1, 2, figsize=(COL, 1.75), sharey=True, gridspec_kw={"width_ratios": [1.35, 1]})
    ys = np.arange(len(pols))[::-1]
    emax = max(s_[1] + (s_[2] if np.isfinite(s_[2]) else 0) for s_ in stats_)
    for y, (p, e, de, l, dl, n, _, o, do) in zip(ys, stats_):
        lab, col, mk = POL[p]
        axs[0].barh(y, e, xerr=de, color=col, height=0.62, error_kw={"elinewidth": 0.7, "capsize": 2})
        axs[0].text(e + (de if np.isfinite(de) else 0) + 1.5, y, f"{e:.0f}", va="center", fontsize=6.5)
        if np.isfinite(o):
            axs[1].errorbar(o, y, xerr=do, fmt="o", color=col, ms=3.5, mec="white", mew=0.5, capsize=0,
                            elinewidth=1.2)
        else:
            axs[1].barh(y, l / 60, xerr=dl / 60, color=col, height=0.62)
    axs[0].set_yticks(ys, [POL[p][0] for p in pols])
    axs[0].set_xlim(0, 10 * np.ceil((emax + 12) / 10))
    axs[0].set_xlabel("Entered too fast (%)")
    if lap0 is not None:
        bud = cfg.get("iso", {}).get("max_lap_overhead_pct", [10])[0]
        axs[1].axvline(0, color="0.6", lw=0.6)
        axs[1].axvline(bud, color="0.6", lw=0.6, ls="--")
        axs[1].text(bud, 1.0, f"+{bud:g} %", transform=axs[1].get_xaxis_transform(), ha="center", va="bottom",
                    fontsize=6.5, color="0.35")
        lo_ = min(-3, min(s_[7] - s_[8] for s_ in stats_ if np.isfinite(s_[7])) - 1)
        hi_ = max(bud + 3, max(s_[7] + s_[8] for s_ in stats_ if np.isfinite(s_[7])) + 1)
        axs[1].set_xlim(lo_, hi_)
        axs[1].set_xlabel("Lap time vs. Std NEF (%)")
    else:
        axs[1].set_xlabel("Lap time (min)")
    axs[1].set_ylim(-0.6, len(pols) - 0.4)
    for ax in axs:
        ax.grid(True, axis="x")
    fig.subplots_adjust(wspace=0.1)
    save(fig, out, "fig4_scenarios")
    n = int(np.median([s_[5] for s_ in stats_]))
    tex = ["\\begin{tabular}{lrrrr}", "\\toprule",
           "Scenario & Entered too fast (\\%) & Per 100\\,km & Lap time (s) & vs.\\ Std NEF \\\\", "\\midrule"]
    for p, e, de, l, dl, _, u, o, do in stats_:
        ov = f"{o:+.1f}\\%" if np.isfinite(o) else "--"
        tex.append(f"{POL[p][0]} & {e:.1f} $\\pm$ {de:.1f} & {u:.0f} & {l:.0f} $\\pm$ {dl:.0f} & {ov} \\\\")
    tex += ["\\bottomrule", "\\end{tabular}", f"% mean $\\pm$ 95\\% CI over {n} seeds; lap overhead paired by seed"]
    (tdir / "tab_scenarios.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")


def fig5(P, out, cfg, rho=None):
    d = Path(P["results"]) / "iso"
    rows = [json.load(open(f, encoding="utf-8")) for f in sorted(d.glob("*.json"))]
    if not rows:
        print("  fig5 : results/.../iso vide (62), sautée")
        return
    df = pd.DataFrame(rows)
    lap0 = df[df["policy"] == "B0_full"].set_index("seed")["mean_lap_s"]
    df["over"] = 100 * (df["mean_lap_s"] - df["seed"].map(lap0)) / df["seed"].map(lap0)
    df["param"] = np.where(df["policy"] == "B2_latency", df.get("latency_ref_s"),
                           np.where(df["policy"].isin(cfg.get("iso", {}).get("tuned", [])), df.get("rho"), np.nan))
    pts_all = {}
    for p in ["B2_latency", "B6_herald_ia", "B0_full", "B5_nef_ia", "B1_prudent"]:
        g = df[df["policy"] == p]
        if g.empty or p not in POL:
            continue
        pts = []
        for prm, h in g.groupby(g["param"].fillna(-1)):
            e, de = ci(100 * h["exposure"])
            pts.append((h["over"].mean(), e, 0.0 if not np.isfinite(de) else de, prm))
        pts_all[p] = sorted(pts)
    xs_main = [x for p, pts in pts_all.items() if p != "B1_prudent" for x, *_ in pts]
    xr = float(10 * np.ceil((max(xs_main + [55]) + 5) / 10))
    fig, ax = plt.subplots(figsize=(COL, 2.45))
    for b_ in cfg.get("iso", {}).get("max_lap_overhead_pct", [10, 25, 50]):
        ax.axvline(b_, color="0.75", lw=0.5, ls=(0, (4, 3)), zorder=0)
        ax.text(b_, 1.0, f"+{b_:g} %", transform=ax.get_xaxis_transform(), ha="center", va="bottom",
                fontsize=6.5, color="0.4")
    for p in ["B2_latency", "B6_herald_ia"]:          # courbes : lissées, bande = IC 95 % sur les graines
        if p not in pts_all:
            continue
        lab, col, _ = POL[p]
        order = sorted(pts_all[p], key=lambda q: -q[3])     # suit le paramètre (ρ ou latence), du plus permissif au plus prudent
        x, y, dy, prm = map(np.array, zip(*order))
        xm, ym = smooth_path(x, y)
        _, ylo = smooth_path(x, np.clip(y - dy, 0, None))
        _, yhi = smooth_path(x, np.clip(y + dy, None, 100))
        if SHOW_SPREAD:
            ax.errorbar(x, y, yerr=[np.minimum(dy, y + 2), np.minimum(dy, 100 - y)], fmt="none", ecolor=col,
                        elinewidth=0.7, alpha=0.55, capsize=0, zorder=2)
        ax.plot(xm, ym, color=col, lw=1.6, label=lab, zorder=3)
        ax.plot(x, y, "o", color=col, ms=2.6, zorder=4)
        if p == "B6_herald_ia" and rho is not None:
            k = np.where(np.isclose(prm, rho))[0]
            if len(k):
                i = int(k[0])
                ax.plot(x[i], y[i], "o", ms=5, mfc=col, mec="white", mew=0.8, zorder=5)
                ax.annotate(f"operating point ($\\rho = {rho:g}$)", (x[i], y[i]), xytext=(10, 6),
                            textcoords="offset points", fontsize=6.5, color=col,
                            arrowprops={"arrowstyle": "-", "color": col, "lw": 0.5})
    for p in ["B0_full", "B5_nef_ia"]:                # points fixes : un seul symbole, IC fin
        if p not in pts_all:
            continue
        lab, col, mk = POL[p]
        x, y, dy, _ = pts_all[p][0]
        if SHOW_SPREAD:
            ax.errorbar(x, y, yerr=[[min(dy, y + 2)], [min(dy, 100 - y)]], fmt=mk, color=col, ms=4.5, mec="white",
                        mew=0.6, capsize=0, elinewidth=0.8, label=lab, zorder=4)
        else:
            ax.plot(x, y, mk, color=col, ms=4.5, mec="white", mew=0.6, label=lab, zorder=4)
    if "B1_prudent" in pts_all:
        lab, col, _ = POL["B1_prudent"]
        x, y, *_ = pts_all["B1_prudent"][0]
        if x > xr:
            ax.annotate("", xy=(xr, y), xytext=(xr - 6, y),
                        arrowprops={"arrowstyle": "-|>", "color": col, "lw": 1.0}, annotation_clip=False)
            ax.plot([], [], color=col, label=f"{lab} (+{x:.0f} %, off scale)")
        else:
            ax.plot(x, y, "v", color=col, ms=4.5, label=lab)
    ax.set_xlabel("Lap time above Standard NEF (%)")
    ax.set_ylabel("Entered too fast (%)")
    ax.set_xlim(min(-5, float(df["over"].min()) - 3), xr)
    ax.set_ylim(-2, 100)
    ax.grid(True)
    ax.legend(loc="upper right", borderaxespad=0.3, labelspacing=0.35, handlelength=1.6)
    save(fig, out, "fig5_iso")


def fig6(P, out, tag):
    base = Path(P["results"]) / f"trajectories_{tag}"
    cand = [("B0_full", "Standard NEF"), ("B5_nef_ia", "NEF + AI"), ("B6_herald_ia", "NEF + AI + HERALD")]
    pols = [(p, lab) for p, lab in cand if (base / p / "trajectory.csv").exists()]
    if len(pols) < 2:
        print(f"  fig6 : trajectoires absentes ({base}), sautée")
        return
    if not any(p == "B6_herald_ia" for p, _ in pols):
        print("  fig6 : ATTENTION, pas de trajectoire HERALD (lancez 64 avec --avec-herald --rho)")
    fig, axs = plt.subplots(len(pols), 1, figsize=(COL, 1.15 * len(pols) + 0.45), sharex=True, sharey=True)
    vmax, sc, t_end = None, None, 0.0
    for ax, (p, lab) in zip(axs, pols):
        tr = pd.read_csv(base / p / "trajectory.csv")
        ep = pd.read_csv(base / p / "episodes.csv")
        un = pd.read_csv(base / p / "unsafe_events.csv")
        L = json.load(open(base / p / "line.json"))["lap_length_m"] / 1000
        vmax = vmax or float(tr["v"].max())
        t_end = max(t_end, float(tr["t"].max()) / 60)
        for _, e in ep.iterrows():
            ax.add_patch(Rectangle((e.t0 / 60, e.s0_m / 1000), (min(e.t1, tr["t"].max()) - e.t0) / 60,
                                   max(e.s1_m - e.s0_m, 15.0) / 1000, color="0.55", alpha=0.35, lw=0, zorder=0))
        sc = ax.scatter(tr["t"] / 60, tr["s_m"] / 1000, c=tr["v"] * 3.6, s=0.35, cmap="viridis", vmin=0,
                        vmax=vmax * 3.6, rasterized=True, zorder=1)
        pos = []
        for _, u in un.iterrows():
            near = tr[(tr["vid"] == u["vid"]) & ((tr["t"] - u["t"]).abs() <= 1.0)]
            if len(near):
                pos.append((u["t"] / 60, near["s_m"].iloc[0] / 1000))
        if pos:
            ax.scatter(*zip(*pos), marker="x", s=9, color="#D55E00", lw=0.7, zorder=2)
        ax.set_title(f"{lab}: {len(un)} entered too fast", loc="left", fontsize=7, pad=2)
        ax.set_ylim(0, L)
        ax.set_ylabel("Position (km)")
    axs[0].set_xlim(0, t_end)
    axs[-1].set_xlabel("Time (min)")
    fig.subplots_adjust(hspace=0.35)
    cb = fig.colorbar(sc, ax=list(axs), shrink=0.85, pad=0.02, aspect=30)
    cb.set_label("Speed (km/h)")
    save(fig, out, "fig6_spacetime")


def tab_robust(P, tdir, rho):
    if rho is None:
        return
    variants = [("Model notice", f"rwon_bm1_herald_rho{rho:g}"),
                ("Bench notice", f"rwon_bm1_nbench_herald_rho{rho:g}"),
                ("Bench notice, real pass schedule", f"rwon_bm1_nbench_sp_herald_rho{rho:g}")]
    pols = ["B0_full", "B5_nef_ia", "B6_herald_ia"]
    lines = []
    for name, tag in variants:
        d = Path(P["results"]) / f"bench3_{tag}"
        rows = [json.load(open(f, encoding="utf-8")) for f in sorted(d.glob("*.json"))]
        if not rows:
            print(f"  tab_robustness : {d.name} absent, variante sautée")
            continue
        b = pd.DataFrame(rows)
        lap0 = b[b["policy"] == "B0_full"].set_index("seed")["mean_lap_s"]
        cells = []
        for p in pols:
            g = b[b["policy"] == p]
            if g.empty:
                cells += ["--", "--"]
                continue
            e, de = ci(100 * g["exposure"])
            o, _ = ci(100 * (g["mean_lap_s"].to_numpy() - g["seed"].map(lap0).to_numpy()) / g["seed"].map(lap0).to_numpy())
            cells += [f"{e:.1f} $\\pm$ {de:.1f}", f"{o:+.1f}\\%"]
        lines.append(f"{name} & " + " & ".join(cells) + " \\\\")
    if not lines:
        return
    tex = ["\\begin{tabular}{lrrrrrr}", "\\toprule",
           " & \\multicolumn{2}{c}{Standard NEF} & \\multicolumn{2}{c}{NEF + AI} & \\multicolumn{2}{c}{NEF + AI + HERALD} \\\\",
           " & Too fast (\\%) & Lap & Too fast (\\%) & Lap & Too fast (\\%) & Lap \\\\", "\\midrule"]
    tex += lines + ["\\bottomrule", "\\end{tabular}",
                    f"% HERALD at rho = {rho:g} (chosen under the model schedule); lap = paired overhead vs. Standard NEF;"
                    " mean +- 95% CI over seeds"]
    (tdir / "tab_robustness.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")
    print("  tab_robustness.tex")


def fig7_ablation(P, out, tdir, cfg):
    """Ablation à temps de tour égal : que perd HERALD sans l'IA, ou sans l'optimisation du budget ?"""
    d = Path(P["results"]) / "iso"
    rows = [json.load(open(f, encoding="utf-8")) for f in sorted(d.glob("*.json"))]
    abl = ["B6_herald_ia", "B6r_herald_sans_ia", "B6u_herald_uniforme"]
    if not rows:
        return
    df = pd.DataFrame(rows)
    if not set(abl[1:]) & set(df["policy"]):
        print("  fig7 : pas de runs d'ablation dans results/.../iso (lancez run_ablation.sh), sautée")
        return
    lap0 = df[df["policy"] == "B0_full"].set_index("seed")["mean_lap_s"]
    df["over"] = 100 * (df["mean_lap_s"] - df["seed"].map(lap0)) / df["seed"].map(lap0)
    fig, ax = plt.subplots(figsize=(COL, 2.3))
    for b_ in cfg.get("iso", {}).get("max_lap_overhead_pct", [10, 25, 50]):
        ax.axvline(b_, color="0.75", lw=0.5, ls=(0, (4, 3)), zorder=0)
        ax.text(b_, 1.0, f"+{b_:g} %", transform=ax.get_xaxis_transform(), ha="center", va="bottom",
                fontsize=6.5, color="0.4")
    styles = {"B6_herald_ia": "-", "B6r_herald_sans_ia": (0, (5, 2)), "B6u_herald_uniforme": (0, (1.5, 1.5))}
    xmax = 0.0
    for p in abl:
        g = df[df["policy"] == p]
        if g.empty:
            continue
        lab, col, _ = POL[p]
        pts = sorted(((h["over"].mean(), 100 * h["exposure"].mean(), r) for r, h in g.groupby("rho")),
                     key=lambda q: -q[2])
        x, y, _ = map(np.array, zip(*pts))
        keep = x <= 75
        xmax = max(xmax, float(x[keep].max()) if keep.any() else 0.0)
        xm, ym = smooth_path(x[keep], y[keep])
        ax.plot(xm, ym, color=col, ls=styles[p], lw=1.6, label=lab, zorder=3)
        ax.plot(x[keep], y[keep], "o", color=col, ms=2.4, zorder=4)
    for p in ["B0_full", "B5_nef_ia"]:
        g = df[df["policy"] == p]
        if len(g):
            lab, col, mk = POL[p]
            ax.plot(g["over"].mean(), 100 * g["exposure"].mean(), mk, color=col, ms=4.5, mec="white", mew=0.6,
                    label=lab, zorder=5)
    ax.set_xlabel("Lap time above Standard NEF (%)")
    ax.set_ylabel("Entered too fast (%)")
    ax.set_xlim(min(-5, float(df["over"].min()) - 3), float(10 * np.ceil((xmax + 5) / 10)))
    ax.set_ylim(-2, 100)
    ax.grid(True)
    ax.legend(loc="upper right", borderaxespad=0.3, labelspacing=0.35, handlelength=2.2)
    save(fig, out, "fig7_ablation")

    t = P["tables_dir"] / "iso_efficiency.csv"
    if not t.exists():
        return
    R = pd.read_csv(t)
    cols = [p for p in ["B0_full", "B5_nef_ia"] + abl if p in set(R["policy"])]
    tex = ["\\begin{tabular}{l" + "r" * len(cols) + "}", "\\toprule",
           "Lap budget & " + " & ".join(POL[p][0] for p in cols) + " \\\\", "\\midrule"]
    for b, sub in R.groupby("budget_pct"):
        cells = []
        for p in cols:
            r = sub[sub["policy"] == p]
            if r.empty or not bool(r["in_budget"].iloc[0]):
                cells.append("--")
            else:
                cells.append(f"{r['exposure_pct'].iloc[0]:.1f}")
        tex.append(f"+{b:g}\\% & " + " & ".join(cells) + " \\\\")
    tex += ["\\bottomrule", "\\end{tabular}",
            "% entered too fast (%) for the best setting of each policy within the lap budget (5 seeds)"]
    (tdir / "tab_ablation.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")
    print("  tab_ablation.tex")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--bench3", default="rwon_bm1_herald", help="suffixe de results/.../bench3_<suffixe>")
    ap.add_argument("--traj", default="rwon_bm1", help="suffixe de results/.../trajectories_<suffixe>")
    ap.add_argument("--rho", type=float, help="ρ de fonctionnement de HERALD, entouré sur fig5")
    a = ap.parse_args()
    cfg = load_config(a.config)
    P = paths(cfg)
    style()
    out = Path(P["fig_dir"]) / "paper"
    tdir = Path(P["tables_dir"]) / "paper"
    tdir.mkdir(parents=True, exist_ok=True)
    need = min_lead_s(cfg)
    print(f"figures du papier -> {out}")
    fig1(P, need, out, tdir)
    fig2(P, out)
    fig3(P, out, tdir, need)
    fig4(P, out, tdir, a.bench3, cfg)
    fig5(P, out, cfg, a.rho)
    fig6(P, out, a.traj)
    tab_robust(P, tdir, a.rho)
    fig7_ablation(P, out, tdir, cfg)
    print(f"tableaux LaTeX -> {tdir}")


if __name__ == "__main__":
    main()
