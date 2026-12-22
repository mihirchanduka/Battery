import math
from dataclasses import dataclass, field

from .model import (FULLY_CHARGED, ChargeModel, Ewma, Profile, split_sessions,
                    state_class)
from .predictors import KalmanPredictor


@dataclass
class Estimate:
    kind: str
    seconds: float = None
    low: float = None
    high: float = None
    power: float = None
    target: float = 100.0
    detail: dict = field(default_factory=dict)


def _slope_power(charge, start, now, energy_full):
    pts = [c for c in charge if c[0] >= max(start, now - 1200)]
    if len(pts) < 2 or pts[-1][0] - pts[0][0] < 180:
        return None
    dp = abs(pts[-1][1] - pts[0][1])
    dt_h = (pts[-1][0] - pts[0][0]) / 3600
    return dp / 100 * energy_full / dt_h if dp > 0 else None


def _charging_session(rate):
    out = []
    for ts, v, s in reversed(rate):
        c = state_class(s)
        if c == 'charging':
            out.append((ts, v))
        elif c is not None:
            break
    return list(reversed(out))


class Estimator:
    SMOOTH_TAU = 180.0

    def __init__(self):
        self.kalman = KalmanPredictor()
        self.profile = Profile([])
        self.charge = ChargeModel()
        self.trained = False
        self._prev = None
        self._prev_ts = None

    def set_models(self, kalman, profile, charge):
        self.kalman, self.profile, self.charge = kalman, profile, charge
        self.trained = True

    def update(self, snap, charge, rate, now):
        live_rate = rate + [(now, snap.energy_rate, snap.state)]
        live_charge = charge + [(now, snap.percentage, snap.state)]
        cls = state_class(snap.state)
        if cls == 'discharging':
            est = self._discharging(snap, live_charge, live_rate, now)
        elif cls == 'charging':
            est = self._charging(snap, live_charge, live_rate, now)
        elif cls == 'idle':
            full = snap.state == FULLY_CHARGED or snap.percentage >= 99
            est = Estimate('full' if full else 'hold', target=snap.charge_target)
        else:
            est = Estimate('unknown')
        return self._smooth(est, now)

    def _discharging(self, snap, charge, rate, now):
        sessions = split_sessions(rate)
        session = sessions[-1] if sessions and sessions[-1][-1][0] >= now - 1 else []
        energy = snap.energy_remaining

        power = self.kalman.live(session, self.profile, energy) if session else None
        if power is not None:
            m = self.kalman.metrics
            seconds = energy / power * 3600
            low = energy / (power * m.q_high) * 3600
            high = energy / (power * m.q_low) * 3600
        else:
            start = session[0][0] if session else now - 1200
            power = _slope_power(charge, start, now, snap.full_energy)
            if power is None:
                return Estimate('calculating')
            seconds = energy / power * 3600
            low = energy / (power * 1.25) * 3600
            high = energy / (power * 0.8) * 3600

        age = session[-1][0] - session[0][0] if session else 0
        if age < 45 and self.profile.hours < 0.5:
            return Estimate('calculating')

        return Estimate('discharging', seconds=seconds, low=low, high=high,
                        power=power,
                        detail={'instant': snap.energy_rate,
                                'hourly': self.profile.typical(now)
                                if self.profile.hours > 0.5 else None})

    def _charging(self, snap, charge, rate, now):
        target = snap.charge_target
        if snap.percentage >= target - 0.5:
            return Estimate('hold', target=target)

        sess = _charging_session(rate)
        ew = Ewma(120)
        r = None
        for ts, v in sess:
            if v > 0.05:
                r = ew.update(ts, v)
        if r is None or r < 0.3:
            start = sess[0][0] if sess else now - 1200
            r = _slope_power(charge, start, now, snap.full_energy)

        secs = self.charge.time_to(snap.percentage, target, r, snap.full_energy)
        if secs is None:
            if snap.time_to_full > 0:
                secs = snap.time_to_full
            else:
                return Estimate('calculating', target=target)
        return Estimate('charging', seconds=secs, low=secs * 0.85,
                        high=secs * 1.15, power=r, target=target,
                        detail={'instant': snap.energy_rate})

    def _smooth(self, est, now):
        prev, prev_ts = self._prev, self._prev_ts
        self._prev, self._prev_ts = est, now
        if (est.seconds is None or prev is None or prev.seconds is None
                or prev.kind != est.kind or prev_ts is None):
            return est
        dt = max(0.0, now - prev_ts)
        predicted = max(0.0, prev.seconds - dt)
        raw = est.seconds
        if raw <= 0 or abs(predicted - raw) / raw > 0.4:
            return est
        a = 1 - math.exp(-dt / self.SMOOTH_TAU)
        smoothed = predicted + a * (raw - predicted)
        k = smoothed / raw
        est.seconds = smoothed
        est.low = est.low * k if est.low else None
        est.high = est.high * k if est.high else None
        return est
