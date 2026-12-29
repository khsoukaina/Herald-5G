#!/usr/bin/env python3
"""81 : tableau de conformité 3GPP de la chaîne d'analyse (pour le papier). Ne lance rien d'autre.
    python 81_tab_3gpp.py --config config/berlin.yaml   -> results/.../tables/paper/tab_3gpp.tex et tab_3gpp.md
"""
import argparse
from pathlib import Path

from herald.config import load_config, paths

# (élément, 3GPP, banc HERALD, statut) ; en LaTeX : \_ et \S sont produits à l'écriture
ROWS = [
    ("NWDAF discovery", "Nnrf_NFManagement (TS 29.510)", "NF registration in the free5GC NRF", "as specified"),
    ("Analytics subscription", "Nnwdaf_EventsSubscription, QOS_SUSTAINABILITY (TS 29.520)",
     "same service and event, subset of parameters", "subset"),
    ("Analytics target", "area or path of interest, any UE (TS 23.288 §6.9)", "one UE (the shuttle)", "deviation"),
    ("Data collection", "OAM, NG-RAN, UPF via DCCF (TS 23.288 §6.2)", "radio KPIs of the trace, pushed every second",
     "deviation"),
    ("Exposure to the AF", "AnalyticsExposure API (TS 29.522)",
     "Monitoring Event channel of the real NEF (TS 29.122); AnalyticsExposure is absent from free5GC", "stand-in"),
    ("Analytics output", "QosSustainabilityInfo: startTs, endTs, threshold, confidence (TS 29.520)",
     "same fields on the Nnwdaf path; the alert itself is carried by the NEF path", "subset"),
    ("Model", "MTLF / AnLF split (TS 23.288, Rel. 17)", "one process, model trained offline", "simplified"),
]


def tex_escape(x: str) -> str:
    return x.replace("_", r"\_").replace("§", r"\S~").replace("&", r"\&")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    a = ap.parse_args()
    P = paths(load_config(a.config))
    d = Path(P["tables_dir"]) / "paper"
    d.mkdir(parents=True, exist_ok=True)
    tex = [r"\begin{tabular}{p{2.1cm}p{4.0cm}p{4.4cm}l}", r"\toprule",
           r"Element & 3GPP & HERALD testbed & Status \\", r"\midrule"]
    tex += [" & ".join(tex_escape(v) for v in row) + r" \\" for row in ROWS]
    tex += [r"\bottomrule", r"\end{tabular}"]
    (d / "tab_3gpp.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")
    md = ["| Element | 3GPP | HERALD testbed | Status |", "|---|---|---|---|"] + ["| " + " | ".join(r) + " |" for r in ROWS]
    (d / "tab_3gpp.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"{d / 'tab_3gpp.tex'} (+ .md)")


if __name__ == "__main__":
    main()
