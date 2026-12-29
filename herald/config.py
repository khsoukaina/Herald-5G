"""Configuration HERALD : chargement YAML (avec « extends »), chemins standard, utilitaires.

Utilisation en ligne de commande :
    python -m herald.config get sbi.interface
    python -m herald.config get sbi.http2_ports --sep " "
    python -m herald.config env free5gc af nwdaf monitor requirement degradation bench replay sbi
        -> variables shell H_<SECTION>_<CLE>=... (utilisé par bench/env.sh)
"""
from __future__ import annotations

import argparse
import copy
import shlex
import json
import math
import os
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "herald.yaml"


class _SafeDict(dict):
    """Laisse intactes les clés inconnues dans str.format_map."""

    def __missing__(self, key):
        return "{" + key + "}"


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _read_yaml(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    parent = data.pop("extends", None)
    if parent:
        base = _read_yaml((path.parent / parent).resolve())
        data = _deep_merge(base, data)
    return data


def load_config(path: str | os.PathLike | None = None) -> dict:
    """Charge la configuration. Ordre : argument, variable HERALD_CONFIG, config/herald.yaml."""
    p = Path(path or os.environ.get("HERALD_CONFIG") or DEFAULT_CONFIG)
    if not p.is_absolute():
        candidate = Path.cwd() / p
        p = candidate if candidate.exists() else ROOT / p
    cfg = _read_yaml(p.resolve())
    cfg["_path"] = str(p.resolve())
    return cfg


def get(cfg: dict, dotted: str, default=None):
    cur = cfg
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def resolve(path) -> Path:
    """Chemin relatif au dossier du projet."""
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def render(obj, ctx: dict):
    """Remplace les {clés} dans toutes les chaînes d'une structure (dict, list, str)."""
    if isinstance(obj, str):
        return obj.format_map(_SafeDict(ctx))
    if isinstance(obj, list):
        return [render(x, ctx) for x in obj]
    if isinstance(obj, dict):
        return {k: render(v, ctx) for k, v in obj.items()}
    return obj


def paths(cfg: dict) -> dict:
    """Emplacements standard de tous les fichiers produits par le kit."""
    d = resolve(cfg["project"]["data_dir"])
    r = resolve(cfg["project"]["results_dir"])
    return {
        "data": d,
        "results": r,
        # banc
        "bench_dir": d / "bench",
        "af_log": d / "bench" / "af_notifications.jsonl",
        "probe_log": d / "bench" / "probes.log",
        "monitor_log": d / "bench" / "monitor_detections.log",
        "nwdaf_log": d / "bench" / "nwdaf_alarms.jsonl",
        "episodes": d / "bench" / "episodes.csv",
        "replay_runs": d / "bench" / "replay_runs.csv",
        "native_check": d / "bench" / "native_check.csv",
        "subscriptions": d / "bench" / "subscriptions.jsonl",
        "channels": d / "bench" / "channels.env",
        "nf_ips": d / "bench" / "nf_ips.json",
        "base_rtt": d / "bench" / "base_rtt_ms",
        "bench_summary": d / "bench" / "bench_summary.csv",
        "bench_replay": d / "bench" / "bench_replay_notice.csv",
        "pcap": d / "bench" / "sbi.pcap",
        "sbi_pairs": d / "bench" / "sbi_pairs.csv",
        "sbi_hops": d / "bench" / "sbi_hops_summary.csv",
        # traces
        "samples": d / "traces" / "samples.parquet",
        "events": d / "traces" / "events.parquet",
        "visits": d / "traces" / "visits.parquet",
        "segments": d / "traces" / "segments.csv",
        "runs": d / "traces" / "runs.csv",
        "persistence": d / "traces" / "persistence.json",
        # prédicteur
        "pred_alarms": d / "predictor" / "event_alarms.csv",
        "pred_fa": d / "predictor" / "false_alarms.csv",
        "pred_metrics": d / "predictor" / "metrics.json",
        "pred_model": d / "predictor" / "model.pkl",
        # préavis
        "notice": d / "notice" / "notice_samples.parquet",
        "notice_fa": d / "notice" / "false_alarms.csv",
        "notice_meta": d / "notice" / "meta.json",
        # vitesse, SUMO
        "speed_dir": d / "speed",
        "sumo_dir": d / "sumo",
        "line_info": d / "sumo" / "line_info.json",
        # résultats
        "cl_dir": r / "closed_loop",
        "cl_summary": r / "closed_loop" / "summary.csv",
        "fig_dir": r / "figures",
        "tables_dir": r / "tables",
    }


def now_ns() -> int:
    return time.time_ns()


def ensure_parent(p: Path) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def write_json(path: Path, obj) -> None:
    ensure_parent(path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, default=_json_default)


def read_json(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _json_default(o):
    try:
        import numpy as np

        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            v = float(o)
            return None if math.isnan(v) else v
        if isinstance(o, np.ndarray):
            return o.tolist()
    except ImportError:
        pass
    if isinstance(o, Path):
        return str(o)
    raise TypeError(f"non sérialisable : {type(o)}")


def lognormal_from_median_p95(median: float, p95: float):
    """Paramètres (mu, sigma) d'une loi log-normale de médiane et de 95e centile donnés."""
    median = max(float(median), 1e-9)
    p95 = max(float(p95), median * 1.0001)
    mu = math.log(median)
    sigma = (math.log(p95) - mu) / 1.6448536269514722
    return mu, sigma


def shell_env(cfg: dict, sections: list[str]) -> list[str]:
    """Aplatit des sections en affectations shell : H_SECTION_CLE='valeur'.

    Une liste de scalaires devient une chaîne séparée par des espaces ; un dictionnaire donne aussi
    H_..._KEYS, la liste de ses clés (pour itérer en bash sur des profils ou des charges)."""
    out = []

    def name(parts):
        return "H_" + "_".join("".join(ch if ch.isalnum() else "_" for ch in str(p)).upper() for p in parts)

    def walk(v, parts):
        if isinstance(v, dict):
            out.append(f"{name(parts)}_KEYS={shlex.quote(' '.join(str(k) for k in v))}")
            for k, x in v.items():
                walk(x, parts + [k])
        elif isinstance(v, list):
            if all(not isinstance(x, (dict, list)) for x in v):
                out.append(f"{name(parts)}={shlex.quote(' '.join(str(x) for x in v))}")
        elif isinstance(v, bool):
            out.append(f"{name(parts)}={'true' if v else 'false'}")
        elif v is not None:
            out.append(f"{name(parts)}={shlex.quote(str(v))}")

    for sec in sections:
        if sec in cfg:
            walk(cfg[sec], [sec])
    P = paths(cfg)
    for k in ("data", "results", "bench_dir", "af_log", "probe_log", "monitor_log", "nwdaf_log", "episodes",
              "replay_runs", "native_check", "subscriptions", "channels", "nf_ips", "base_rtt", "pcap",
              "pred_model", "samples"):
        out.append(f"{name(['path', k])}={shlex.quote(str(P[k]))}")
    return out


def _cli():
    ap = argparse.ArgumentParser(description="Lire une valeur de la configuration HERALD")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("key")
    g.add_argument("--config", default=None)
    g.add_argument("--sep", default=None, help="séparateur pour une liste (ex. ' ')")
    g.add_argument("--json", action="store_true")
    e = sub.add_parser("env")
    e.add_argument("sections", nargs="+")
    e.add_argument("--config", default=None)
    a = ap.parse_args()
    cfg = load_config(a.config)
    if a.cmd == "env":
        print("\n".join(shell_env(cfg, a.sections)))
        return
    v = get(cfg, a.key)
    if v is None:
        sys.exit(f"clé absente : {a.key}")
    if a.json:
        print(json.dumps(v))
    elif isinstance(v, list) and a.sep is not None:
        print(a.sep.join(str(x) for x in v))
    else:
        print(v)


if __name__ == "__main__":
    _cli()
