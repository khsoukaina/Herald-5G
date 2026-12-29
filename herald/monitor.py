"""Moniteur du contrat de préavis : test séquentiel (SPRT) sur les résultats, CUSUM sur le délai de la chaîne."""
from __future__ import annotations

import math


class SPRT:
    """H0 : P(préavis < garanti) = p0 (contrat tenu) contre H1 : = ratio × p0."""

    def __init__(self, ratio: float = 5.0, alpha: float = 0.01, beta: float = 0.01):
        self.ratio = float(ratio)
        self.A = math.log((1 - beta) / alpha)
        self.B = math.log(beta / (1 - alpha))
        self.llr = 0.0
        self.alarm = False
        self.n = 0

    def update(self, violated: bool, p0: float) -> bool:
        # p0 doit laisser de la place à H1 = ratio x p0 < 1 ; l'appelant ne teste que les promesses
        # ε <= 0,99 / ratio (sinon il n'y a rien à surveiller : la loi ne promet rien sur ce tronçon)
        p0 = min(max(float(p0), 1e-6), 0.99 / self.ratio)
        p1 = self.ratio * p0
        self.llr += math.log(p1 / p0) if violated else math.log((1 - p1) / (1 - p0))
        self.n += 1
        if self.llr >= self.A:
            self.alarm = True
        elif self.llr <= self.B:
            self.llr = 0.0  # H0 acceptée : on repart de zéro
        return self.alarm


class CUSUM:
    """Détecte une hausse du délai moyen de la chaîne de notification."""

    def __init__(self, mu0: float, sigma: float, k: float = 0.5, h: float = 5.0):
        self.mu0 = float(mu0)
        self.sigma = max(float(sigma), 1e-9)
        self.k = float(k)
        self.h = float(h)
        self.s = 0.0
        self.alarm = False
        self.n = 0

    def update(self, x: float) -> bool:
        self.s = max(0.0, self.s + (float(x) - self.mu0) / self.sigma - self.k)
        self.n += 1
        if self.s > self.h:
            self.alarm = True
        return self.alarm


class RobustCUSUM:
    """CUSUM de Bernoulli sur le délai de la chaîne, insensible à la longue queue des délais.

    Chaque délai observé est comparé à un seuil fixe : médiane sous H0 + shift/2. Sous H0, la part des délais
    au-dessus du seuil vaut p0 ; si la chaîne prend `shift` secondes de plus, elle vaut p1. Les deux sont
    estimées sur les délais de référence eux-mêmes, donc un délai extrême isolé ne pèse qu'un pas.
    Alarme quand le rapport de vraisemblance cumulé dépasse h (11,5 : ~5 délais anormaux d'affilée).
    """

    def __init__(self, ref_delays, shift: float = 1.0, h: float = 11.5):
        import numpy as np
        rd = np.asarray(ref_delays, float)
        rd = rd[np.isfinite(rd)]
        if len(rd) == 0:
            rd = np.array([0.0])
        self.shift = float(shift)
        self.thr = float(np.median(rd)) + self.shift / 2
        self.p0 = float(min(max((rd > self.thr).mean(), 1e-3), 0.5))
        self.p1 = float(min(max((rd + self.shift > self.thr).mean(), self.p0 + 0.05), 0.999))
        self.up = math.log(self.p1 / self.p0)
        self.down = math.log((1 - self.p1) / (1 - self.p0))
        self.h = float(h)
        self.s = 0.0
        self.alarm = False
        self.n = 0

    def update(self, x: float) -> bool:
        self.s = max(0.0, self.s + (self.up if float(x) > self.thr else self.down))
        self.n += 1
        if self.s > self.h:
            self.alarm = True
        return self.alarm
