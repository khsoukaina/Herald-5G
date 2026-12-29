"""Boucle fermée SUMO : navettes sur une ligne en boucle, dégradations rejouées par segment,
sources d'alerte (réactive, seuil de garde, prédiction, flotte), politique de vitesse, moniteur de contrat."""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .monitor import CUSUM, SPRT, RobustCUSUM  # noqa: F401
from .speed import NEG, policy_sources
from .sumo_util import binary


# ---------------------------------------------------------------------------
# Épisodes de dégradation par segment (processus de renouvellement alterné)
# ---------------------------------------------------------------------------
class Schedule:
    def __init__(self, starts, ends):
        self.starts = list(starts)
        self.ends = list(ends)

    def active(self, t: float) -> int:
        i = bisect.bisect_right(self.starts, t) - 1
        if i >= 0 and t < self.ends[i]:
            return i
        return -1


def make_schedule(rng, p: float, mean_on: float, horizon: float) -> Schedule:
    """Fraction de temps dégradée ≈ p ; durée moyenne d'une dégradation = mean_on (T_c)."""
    if p <= 0 or mean_on <= 0:
        return Schedule([], [])
    p = min(float(p), 0.95)
    mean_off = mean_on * (1.0 - p) / p
    starts, ends = [], []
    t = 0.0
    if rng.random() < p:
        d = rng.exponential(mean_on)
        starts.append(0.0)
        ends.append(d)
        t = d
    while t < horizon:
        t += rng.exponential(mean_off)
        d = rng.exponential(mean_on)
        starts.append(t)
        ends.append(t + d)
        t += d
    return Schedule(starts, ends)


# ---------------------------------------------------------------------------
# État d'une navette
# ---------------------------------------------------------------------------
@dataclass
class Warn:
    seg: int
    t_rx: float
    source: str
    phantom: bool = False
    useful: bool = False


@dataclass
class Shuttle:
    vid: str
    t_depart: float
    seg: int = -1
    mode: str = "normal"  # normal | crawl | mrm
    t_stopped: float | None = None
    enc_key: tuple | None = None
    warns: list = field(default_factory=list)
    fired: set = field(default_factory=set)
    sampled: dict = field(default_factory=dict)
    seen: set = field(default_factory=set)
    inbox: list = field(default_factory=list)
    last_s: float | None = None
    lap_t0: float = 0.0
    lap_times: list = field(default_factory=list)
    dist_m: float = 0.0


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------
class LineSim:
    def __init__(self, cfg, policy_name, table, seg_sumo, samples, fa_rates, T_c, info, rng,
                 breach_at=None, breach_delta=0.0, monitor=None, reactive_delays=None,
                 rewarn=None, gui=False, log_traj=False):
        self.cfg = cfg
        sh, sim = cfg["shuttle"], cfg["sim"]
        self.v0, self.vmax = float(sh["v0"]), float(sh["v_max"])
        self.a_c, self.a_e, self.a_acc = float(sh["a_c"]), float(sh["a_e"]), float(sh["a_acc"])
        self.t_p, self.tol, self.mrm_hold = float(sh["t_p"]), float(sh["tol"]), float(sh["mrm_hold_s"])
        self.dt = float(sim["step_s"])
        self.H = int(sim["lookahead_s"])
        self.cap_look = float(sim["cap_lookahead_m"])
        # None = ancienne courbe (vise v0 pile à l'entrée du segment) ; un nombre = marge en m + un pas de temps
        bm = sim.get("brake_margin_m")
        self.brake_margin = None if bm is None else float(bm)
        self.rng = rng
        self.info = info
        self.L = float(info["lap_length_m"])
        self.offsets = info["offsets"]

        self.starts = seg_sumo["s_start"].to_numpy(float)
        self._starts_list = self.starts.tolist()
        self.lengths = seg_sumo["length"].to_numpy(float)
        self.cluster = seg_sumo["cluster"].to_numpy(int)
        self.J = len(self.starts)
        self.caps = table["v_cap"].to_numpy(float)
        self.eps = table["eps"].to_numpy(float)
        self.nu = table["nu_s"].to_numpy(float)

        pol = cfg["policies"][policy_name]
        keys = policy_sources(cfg, pol)
        self.fleet = "fleet" in keys
        self.sources = [k for k in keys if k != "fleet"]
        self.samples = samples
        self.fa_rates = {k: float(fa_rates.get(k, 0.0)) for k in self.sources}
        self.min_ev = int(cfg["traces"]["min_events_per_cluster"])
        self.relay = float(cfg["fleet"]["relay_delay_s"])
        self.max_age = float(cfg["fleet"]["max_age_s"])

        horizon = float(sim["max_time_s"]) + 10.0
        p = seg_sumo["p_deg"].to_numpy(float)
        self.sched = [make_schedule(rng, p[j], float(T_c), horizon) for j in range(self.J)]

        self.breach_at = breach_at
        self.breach_delta = float(breach_delta or 0.0)
        mon_on = bool(pol.get("monitor", False)) if monitor is None else bool(monitor)
        self.monitor_on = mon_on and pol["kind"] == "herald"
        m = cfg["herald"]["monitor"]
        self.sprt = SPRT(m["sprt_ratio"], m["alpha"], m["beta"])
        # seules les vraies promesses sont testées : ε petit devant 1 / ratio (sinon H1 n'existe pas)
        self.sprt_eps_max = float(m.get("sprt_eps_max", 0.99 / float(m["sprt_ratio"])))
        rd = np.asarray(reactive_delays if reactive_delays is not None else [1.0], float)
        rd = rd[np.isfinite(rd)]
        self.cusum = RobustCUSUM(rd, float(m.get("cusum_shift_s", 1.0)), float(m.get("cusum_h", 11.5)))
        self.fallback = False
        self.alarm_t = None
        self.alarm_by = None

        self.states: dict[str, Shuttle] = {}
        self.finished: list[Shuttle] = []
        self.m = {"hits": 0, "unsafe": 0, "safe": 0, "false_slowdowns": 0, "mrm_time_s": 0.0,
                  "hits_after_breach": 0, "unsafe_after_breach": 0, "unsafe_breach_undetected": 0,
                  "warnings": 0, "useful_warnings": 0,
                  "hits_repeat": 0, "unsafe_repeat": 0, "hits_warned": 0,
                  "sprt_tests": 0, "sprt_violations": 0, "sprt_eps_sum": 0.0, "sprt_no_promise": 0}
        # True : une navette peut être ré-avertie à chaque passage dans une dégradation qui dure
        self.rewarn = bool(sim.get("rewarn_each_pass", False)) if rewarn is None else bool(rewarn)
        self.gui, self.log_traj = bool(gui), bool(log_traj)
        self.traj, self._last_log, self._color, self._gui_t = [], {}, {}, -1e9
        self.unsafe_log = []

    # -- géométrie ---------------------------------------------------------
    def seg_of(self, s: float) -> int:
        j = bisect.bisect_right(self._starts_list, s) - 1
        return min(max(j, 0), self.J - 1)

    def ahead(self, s: float, j: int) -> float:
        return (self.starts[j] - s) % self.L

    # -- préavis ------------------------------------------------------------
    def sample_notice(self, src: str, j: int, t: float) -> float:
        by = self.samples[src]
        arr = by.get(int(self.cluster[j]))
        if arr is None or len(arr) < self.min_ev:
            arr = by["__all__"]
        x = float(arr[self.rng.integers(len(arr))])
        if self.breach_at is not None and t >= self.breach_at and x > NEG / 2:
            x -= self.breach_delta
        return x

    def notice_for(self, st: Shuttle, j: int, ep: int, src: str, t: float) -> float:
        key = (j, ep, src)
        if key not in st.sampled:
            st.sampled[key] = self.sample_notice(src, j, t)
        return st.sampled[key]

    # -- événements ----------------------------------------------------------
    def leave_segment(self, st: Shuttle, j: int) -> None:
        mine = [w for w in st.warns if w.seg == j]
        if any(not w.useful for w in mine):
            self.m["false_slowdowns"] += 1
        st.warns = [w for w in st.warns if w.seg != j]
        if st.mode == "crawl":
            st.mode = "normal"
        st.enc_key = None
        if self.rewarn:
            st.fired = {k for k in st.fired if k[0] != j}
            st.sampled = {k: v for k, v in st.sampled.items() if k[0] != j}

    def hit(self, st: Shuttle, j: int, ep: int, v: float, t: float) -> None:
        self.m["hits"] += 1
        repeat = (j, ep) in st.seen
        st.seen.add((j, ep))
        if repeat:
            self.m["hits_repeat"] += 1
        got = [w for w in st.warns if w.seg == j and t >= w.t_rx]
        if got:
            self.m["hits_warned"] += 1
        for w in got:
            if not w.useful:
                self.m["useful_warnings"] += 1
            w.useful = True
        realized = max((t - w.t_rx for w in got), default=NEG)
        unsafe = v > self.v0 + self.tol
        after_breach = self.breach_at is not None and t >= self.breach_at
        if unsafe:
            self.m["unsafe"] += 1
            if repeat:
                self.m["unsafe_repeat"] += 1
            self.unsafe_log.append({"t": t, "vid": st.vid, "seg": j, "v": v, "realized_notice_s": realized})
            st.mode, st.t_stopped = "mrm", None
        else:
            self.m["safe"] += 1
            st.mode = "crawl"
        if after_breach:
            self.m["hits_after_breach"] += 1
            if unsafe:
                self.m["unsafe_after_breach"] += 1
                if self.alarm_t is None:
                    self.m["unsafe_breach_undetected"] += 1
        if self.monitor_on and self.alarm_t is None:
            a1 = False
            # la promesse « préavis >= nu avec probabilité 1 - eps » ne sert que si le segment est prévu
            # au-dessus de v0 ; là où la table impose déjà v0, aucun préavis n'est nécessaire
            planned = np.isfinite(self.eps[j]) and np.isfinite(self.nu[j]) and self.caps[j] > self.v0 + self.tol
            if planned and self.eps[j] > self.sprt_eps_max:
                self.m["sprt_no_promise"] += 1   # la loi ne promet rien ici (ε ~ 1) : rien à tester
            elif planned:
                viol = realized < self.nu[j]
                self.m["sprt_tests"] += 1
                self.m["sprt_violations"] += int(viol)
                self.m["sprt_eps_sum"] += float(self.eps[j])
                a1 = self.sprt.update(viol, self.eps[j])
            a2 = False
            if "reactive" in self.sources:
                n_r = self.notice_for(st, j, ep, "reactive", t)
                if n_r > NEG / 2:
                    a2 = self.cusum.update(-n_r)
            if a1 or a2:
                self.alarm_t, self.alarm_by, self.fallback = t, ("SPRT" if a1 else "CUSUM"), True
        if self.fleet:
            for other in self.states.values():
                if other is not st:
                    other.inbox.append((j, t + self.relay))

    # -- pas de contrôle ------------------------------------------------------
    def control(self, T, vid: str, t: float, road: str, lane_pos: float, v: float) -> None:
        st = self.states[vid]
        if road not in self.offsets:
            return
        s = (self.offsets[road] + lane_pos) % self.L
        st.dist_m += v * self.dt
        if st.last_s is not None and s + self.L / 2 < st.last_s:
            st.lap_times.append(t - st.lap_t0)
            st.lap_t0 = t
        st.last_s = s

        j = self.seg_of(s)
        if j != st.seg:
            if st.seg >= 0:
                self.leave_segment(st, st.seg)
            st.seg = j

        ep = self.sched[j].active(t)
        if ep >= 0:
            key = (j, ep)
            if st.enc_key != key:
                st.enc_key = key
                self.hit(st, j, ep, v, t)
            if st.mode == "normal":
                st.mode = "crawl"
        elif st.mode == "crawl":
            st.mode = "normal"

        if self.log_traj and t - self._last_log.get(vid, -1e9) >= 1.0:
            self._last_log[vid] = t
            self.traj.append((round(t, 1), vid, round(s, 1), round(v, 2), st.mode, j))
        if self.gui and self._color.get(vid) != st.mode:
            self._color[vid] = st.mode
            try:
                T.vehicle.setColor(vid, {"normal": (0, 150, 80, 255), "crawl": (240, 160, 0, 255),
                                         "mrm": (229, 0, 81, 255)}[st.mode])
            except Exception:
                pass
        if st.mode == "mrm":
            self.m["mrm_time_s"] += self.dt
            if v < 0.05 and st.t_stopped is None:
                st.t_stopped = t
            if st.t_stopped is not None and t - st.t_stopped >= self.mrm_hold:
                st.mode = "crawl" if ep >= 0 else "normal"
                st.t_stopped = None
            else:
                T.vehicle.setSpeed(vid, max(0.0, v - self.a_e * self.dt))
                return

        v_proj = max(v, self.v0)
        # 1) avertissements des sources réseau, d'après la trajectoire projetée
        for k in range(1, self.H + 1):
            jk = self.seg_of((s + v_proj * k) % self.L)
            if jk == j:
                continue
            epk = self.sched[jk].active(t + k)
            if epk < 0:
                continue
            t_hit = t + k
            for src in self.sources:
                fk = (jk, epk, src)
                if fk in st.fired:
                    continue
                n = self.notice_for(st, jk, epk, src, t)
                if n > 0 and t >= t_hit - n:
                    st.fired.add(fk)
                    st.warns.append(Warn(jk, t, src))
                    self.m["warnings"] += 1
            break
        # 2) fausses alertes des sources prédictives
        for src, rate in self.fa_rates.items():
            if rate <= 0 or self.rng.random() >= rate * v * self.dt / 1000.0:
                continue
            n = NEG
            for _ in range(10):
                n = self.sample_notice(src, j, t)
                if n > 0:
                    break
            if n <= 0:
                continue
            jf = self.seg_of((s + v_proj * n) % self.L)
            if jf != j:
                st.warns.append(Warn(jf, t, src, phantom=True))
                self.m["warnings"] += 1
        # 3) messages de flotte
        if st.inbox:
            keep = []
            for (jf, t_av) in st.inbox:
                if t < t_av:
                    keep.append((jf, t_av))
                elif t - t_av <= self.max_age and jf != j and not any(w.seg == jf and w.source == "fleet" for w in st.warns):
                    st.warns.append(Warn(jf, t_av, "fleet"))
                    self.m["warnings"] += 1
            st.inbox = keep

        # vitesse désirée
        cap = self.v0 if self.fallback else self.caps[j]
        v_des = cap
        if st.mode == "crawl":
            v_des = min(v_des, self.v0)
        jj, d = j, self.ahead(s, (j + 1) % self.J)
        while d <= self.cap_look:
            jj = (jj + 1) % self.J
            c = self.v0 if self.fallback else self.caps[jj]
            v_des = min(v_des, self._brake_v(c, d, v))
            d += self.lengths[jj]
            if jj == j:
                break
        for w in st.warns:
            if t < w.t_rx + self.t_p:
                continue
            if w.seg == j:
                v_des = min(v_des, self.v0)
            else:
                v_des = min(v_des, self._brake_v(self.v0, self.ahead(s, w.seg), v))
        if v_des < v:
            v_cmd = max(v_des, v - self.a_c * self.dt)
        else:
            v_cmd = min(v_des, v + self.a_acc * self.dt)
        T.vehicle.setSpeed(vid, max(0.0, v_cmd))

    # -- boucle principale ---------------------------------------------------
    def run(self, T, max_time: float) -> None:
        import traci.constants as tc

        variables = [tc.VAR_ROAD_ID, tc.VAR_LANEPOSITION, tc.VAR_SPEED]
        t = 0.0
        if self.gui:
            self._gui_setup(T)
        while T.simulation.getMinExpectedNumber() > 0 and t < max_time:
            T.simulationStep()
            t = T.simulation.getTime()
            if self.gui and t - self._gui_t >= 1.0:
                self._gui_t = t
                self._gui_update(T, t)
            for vid in T.simulation.getArrivedIDList():
                st = self.states.pop(vid, None)
                if st is not None:
                    self.finished.append(st)
            for vid in T.simulation.getDepartedIDList():
                T.vehicle.subscribe(vid, variables)
                self.states[vid] = Shuttle(vid=vid, t_depart=t, lap_t0=t)
            res = T.vehicle.getAllSubscriptionResults()
            for vid, val in res.items():
                if vid in self.states:
                    self.control(T, vid, t, val[tc.VAR_ROAD_ID], val[tc.VAR_LANEPOSITION], val[tc.VAR_SPEED])
        self.finished.extend(self.states.values())
        self.t_end = t

    def _brake_v(self, c: float, d: float, v: float) -> float:
        """Vitesse permise à la distance d d'un point où il faut rouler à c (freinage a_c)."""
        if self.brake_margin is not None:
            d = max(d - self.brake_margin - v * self.dt, 0.0)
        return math.sqrt(c * c + 2 * self.a_c * d)

    # -- sumo-gui : segments dessinés sur la ligne, rouges pendant une dégradation ----------------
    def _edge_at(self, x: float):
        x = x % self.L
        best = None
        for e in self.info["edges"]:
            if self.offsets[e] <= x:
                best = e
        best = best or self.info["edges"][0]
        length = float(self.info["lengths"][best])
        return best, min(max(x - self.offsets[best], 0.0), length - 0.01)

    def _gui_setup(self, T) -> None:
        try:
            for j in range(self.J):
                pts = [T.simulation.convert2D(*self._edge_at(x))
                       for x in np.linspace(self.starts[j], self.starts[j] + self.lengths[j] - 0.1, 6)]
                T.polygon.add(f"seg{j}", pts, (190, 190, 190, 255), False, "segment", 5, 3)
        except Exception as e:
            print(f"(sumo-gui : segments non dessinés : {e})")
            self._gui_seg = False

    def _gui_update(self, T, t: float) -> None:
        if not getattr(self, "_gui_seg", True):
            return
        try:
            for j in range(self.J):
                on = self.sched[j].active(t) >= 0
                T.polygon.setColor(f"seg{j}", (229, 0, 81, 255) if on else (190, 190, 190, 255))
        except Exception:
            pass

    def results(self) -> dict:
        laps = [x for st in self.finished for x in st.lap_times]
        km = sum(st.dist_m for st in self.finished) / 1000.0
        m = dict(self.m)
        m.update({
            "n_laps": len(laps),
            "mean_lap_s": float(np.mean(laps)) if laps else float("nan"),
            "std_lap_s": float(np.std(laps)) if laps else float("nan"),
            "km": km,
            "sim_time_s": self.t_end,
            "exposure": m["unsafe"] / m["hits"] if m["hits"] else float("nan"),
            "rewarn_each_pass": self.rewarn,
            "sprt_tests": m["sprt_tests"],
            "sprt_violation_rate": m["sprt_violations"] / m["sprt_tests"] if m["sprt_tests"] else float("nan"),
            "sprt_eps_mean": m["sprt_eps_sum"] / m["sprt_tests"] if m["sprt_tests"] else float("nan"),
            "sprt_no_promise": m["sprt_no_promise"],
            "sprt_promise_share": (m["sprt_tests"] / (m["sprt_tests"] + m["sprt_no_promise"])
                                   if (m["sprt_tests"] + m["sprt_no_promise"]) else float("nan")),
            "cusum_thr_s": self.cusum.thr, "cusum_p0": self.cusum.p0, "cusum_p1": self.cusum.p1,
            "brake_margin_m": self.brake_margin,
            "repeat_share": m["hits_repeat"] / m["hits"] if m["hits"] else float("nan"),
            "warned_share": m["hits_warned"] / m["hits"] if m["hits"] else float("nan"),
            "unsafe_per_100km": 100.0 * m["unsafe"] / km if km > 0 else float("nan"),
            "false_slowdowns_per_km": m["false_slowdowns"] / km if km > 0 else float("nan"),
            "monitor_alarm_t": self.alarm_t,
            "monitor_alarm_by": self.alarm_by,
            "breach_at": self.breach_at,
            "detection_delay_s": (self.alarm_t - self.breach_at) if (self.alarm_t is not None and self.breach_at is not None) else None,
        })
        return m


# ---------------------------------------------------------------------------
# Lancement d'une simulation
# ---------------------------------------------------------------------------
def samples_by_source(notice: pd.DataFrame, keys: list[str]) -> dict:
    from .speed import src_key

    n = notice.copy()
    n["key"] = [src_key(s, p if s != "reactive" else None) for s, p in zip(n["source"], n["param"])]
    out = {}
    for k in keys:
        sub = n[n["key"] == k]
        if sub.empty:
            raise KeyError(f"aucun échantillon de préavis pour la source {k}")
        vals = sub["notice_s"].to_numpy(float)
        vals = np.where(np.isfinite(vals), vals, NEG)
        d = {"__all__": vals}
        for c, idx in sub.groupby("cluster").indices.items():
            d[int(c)] = vals[idx]
        out[k] = d
    return out


def start_traci(cfg: dict, cfg_file: Path, seed: int, gui: bool):
    if gui or not cfg["sim"].get("use_libsumo", True):
        import traci as T

        cmd = [binary("sumo-gui" if gui else "sumo"), "-c", str(cfg_file), "--seed", str(seed)]
        if gui:
            vs = Path(cfg_file).parent / "gui_view.xml"
            vs.write_text('<viewsettings>\n  <scheme name="herald">\n'
                          '    <background backgroundColor="255,255,255"/>\n'
                          f'    <vehicles vehicleMode="0" vehicleQuality="0" '
                          f'vehicle_exaggeration="{float(cfg["sim"].get("gui_vehicle_scale", 15)):g}" vehicle_minSize="5"/>\n'
                          '  </scheme>\n</viewsettings>\n', encoding="utf-8")
            cmd += ["--start", "--quit-on-end", "--gui-settings-file", str(vs),
                    "--delay", str(int(cfg["sim"].get("gui_delay_ms", 50)))]
    else:
        import libsumo as T

        cmd = [binary("sumo"), "-c", str(cfg_file), "--seed", str(seed)]
    T.start(cmd)
    return T
