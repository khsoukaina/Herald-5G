"""Échantillonneurs de délais : détection (banc), maillons SBI (capture), avec repli marqué « fallback »."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import lognormal_from_median_p95


class DelayModel:
    """Fournit des échantillons de délais en secondes et la provenance de chaque type."""

    def __init__(self, cfg: dict, bench: pd.DataFrame | None, sbi_pairs: pd.DataFrame | None, rng):
        self.cfg = cfg
        self.rng = rng
        self.bench = bench if bench is not None and not bench.empty else None
        self.sbi = sbi_pairs if sbi_pairs is not None and not sbi_pairs.empty else None
        fb = cfg["fallback_delays_ms"]
        self._fb_detect = lognormal_from_median_p95(fb["detect"]["median"], fb["detect"]["p95"])
        self._fb_hop = lognormal_from_median_p95(fb["hop"]["median"], fb["hop"]["p95"])
        self.provenance: dict[str, str] = {}

    # -- utilitaires --------------------------------------------------------
    def _lognormal(self, params, n):
        mu, sigma = params
        return self.rng.lognormal(mu, sigma, n) / 1000.0

    def _empirical(self, values_ms: np.ndarray, n):
        return self.rng.choice(values_ms, size=n, replace=True) / 1000.0

    # -- délais mesurés sur le banc ----------------------------------------------
    def native(self, source: str):
        """Délais complets mesurés nativement (ms) pour une source, ou None."""
        if self.bench is None:
            return None
        v = self.bench.loc[(self.bench["source"] == source) & self.bench["delay_ms"].notna(), "delay_ms"]
        return v.to_numpy(float) if len(v) >= 5 else None

    def detect(self, fraction: float, n: int) -> np.ndarray:
        """Délai de détection du moniteur pour un seuil donné (secondes)."""
        key = f"detect@{fraction:g}"
        if self.bench is not None:
            m = (self.bench["source"] == "emulated") & np.isclose(self.bench["fraction"].astype(float), fraction)
            v = self.bench.loc[m & self.bench["det_delay_ms"].notna(), "det_delay_ms"].to_numpy(float)
            if len(v) >= 5:
                self.provenance[key] = "banc (moniteur émulé)"
                return self._empirical(v, n)
        self.provenance[key] = "fallback"
        return self._lognormal(self._fb_detect, n)

    def hop(self, src: str, dst: str, n: int) -> np.ndarray:
        """Délai d'un maillon : mesure exacte (capture ou journaux), sinon délais groupés de tous les
        échanges SBI HTTP/2 mesurés entre NF du même cœur, sinon valeur de secours."""
        key = f"hop {src}->{dst}"
        if self.sbi is not None:
            m = (self.sbi["src_name"] == src) & (self.sbi["dst_name"] == dst)
            v = self.sbi.loc[m, "latency_ms"].to_numpy(float)
            if len(v) >= 5:
                origin = self.sbi.loc[m, "proto"].iloc[0] if "proto" in self.sbi else ""
                self.provenance[key] = "journaux du banc" if origin == "af-log" else "capture SBI"
                return self._empirical(v, n)
            if "proto" in self.sbi:
                pool = self.sbi.loc[self.sbi["proto"] == "http2", "latency_ms"].to_numpy(float)
                if len(pool) >= 20:
                    self.provenance[key] = "capture SBI (maillon absent : délais SBI groupés)"
                    return self._empirical(pool, n)
        self.provenance[key] = "fallback"
        return self._lognormal(self._fb_hop, n)

    def chain(self, name: str, n: int) -> np.ndarray:
        hops = self.cfg["sbi"]["chains"][name]
        total = np.zeros(n)
        for src, dst in hops:
            total += self.hop(src, dst, n)
        return total

    def uses_fallback(self) -> bool:
        return any(v == "fallback" for v in self.provenance.values())
