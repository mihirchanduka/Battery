import math
from dataclasses import dataclass

from .model import (MAX_HOLD, MIN_FUTURE, POINT_EVERY, RECENCY_HALF_LIFE,
                    TAU_SLOW, Ewma, Profile, _day, _future_average,
                    _weighted_quantile, split_sessions)

MIN_POWER = 0.3
BACKTEST_T = 2 * 3600


@dataclass
class Metrics:
    error: float = None
    q_low: float = 0.80
    q_high: float = 1.25
    sessions: int = 0


class Dataset:
    def __init__(self, rate, now):
        self.sessions = split_sessions(rate)
        self.profile = Profile(self.sessions)
        self.excl = [_day(s[0][0]) for s in self.sessions]
        self.points = []
        for sess in self.sessions:
            pts, last = {}, None
            for i, (ts, _v) in enumerate(sess):
                if last is not None and ts - last < POINT_EVERY:
                    continue
                last = ts
                y, fut = _future_average(sess, i, ts)
                if y is not None and fut >= MIN_FUTURE:
                    pts[i] = (ts, y, 0.5 ** ((now - ts) / RECENCY_HALF_LIFE))
            self.points.append(pts)
        self.usable = [si for si, pts in enumerate(self.points) if pts]

        diffs = sorted((b[1] - a[1]) ** 2 for s in self.sessions
                       for a, b in zip(s, s[1:]) if b[0] - a[0] <= 120)
        self.noise_var = max(0.25, diffs[len(diffs) // 2] / 2) if diffs else 4.0


class KalmanPredictor:
    GRID_TAU = (600, 1800, 3600, 7200, 21600)
    GRID_RATIO = (1 / 30, 1 / 300, 1 / 3000)

    def __init__(self):
        self.tau = 3600
        self.ratio = 1 / 300
        self.noise = 4.0
        self.metrics = Metrics()

    @staticmethod
    def _clamp(p):
        return max(p, MIN_POWER)

    @staticmethod
    def _average(x, mu, tau, T):
        return mu + (x - mu) * tau / T * (1 - math.exp(-T / tau))

    def _run(self, sess, profile, excl, tau, ratio, r, points=None):
        slow = Ewma(TAU_SLOW)
        x = P = prev = None
        out = []
        for i, (ts, v) in enumerate(sess):
            s = slow.update(ts, v)
            hourly = profile.typical(ts, excl)
            mu = hourly if hourly is not None else s
            if x is None:
                x, P = v, r
            else:
                dt = min(max(ts - prev, 0), MAX_HOLD)
                f = math.exp(-dt / tau)
                x = mu + (x - mu) * f
                P = P * f * f + ratio * r * dt
                K = P / (P + r)
                x += K * (v - x)
                P *= 1 - K
            prev = ts
            if points is None or i in points:
                out.append((ts, x, mu))
        return out

    def train(self, ds):
        self.noise = ds.noise_var
        if not ds.usable:
            self.metrics = Metrics()
            return self

        configs = [(t, q) for t in self.GRID_TAU for q in self.GRID_RATIO]
        preds, loss = {}, {}
        for cfg in configs:
            tau, ratio = cfg
            for si in ds.usable:
                pts = ds.points[si]
                run = self._run(ds.sessions[si], ds.profile, ds.excl[si],
                                tau, ratio, self.noise, set(pts))
                p = [(ts, self._clamp(self._average(x, mu, tau, BACKTEST_T)))
                     for ts, x, mu in run]
                preds[cfg, si] = p
                targets = [pts[i] for i in sorted(pts)]
                loss[cfg, si] = sum(w * abs(math.log(pp / y))
                                    for (_t, pp), (_ts, y, w) in zip(p, targets))

        total = {cfg: sum(loss[cfg, si] for si in ds.usable) for cfg in configs}
        self.tau, self.ratio = min(configs, key=total.get)

        err, logs = [], []
        for si in ds.usable:
            best = min(configs, key=lambda cfg: total[cfg] - loss[cfg, si])
            targets = {ts: (y, w) for ts, y, w in ds.points[si].values()}
            for ts, p in preds[best, si]:
                y, w = targets[ts]
                err.append((abs(p / y - 1), w))
                logs.append((math.log(y / p), w))

        m = Metrics()
        if err:
            m.error = _weighted_quantile(err, 0.5)
            m.q_low = math.exp(_weighted_quantile(logs, 0.15))
            m.q_high = math.exp(_weighted_quantile(logs, 0.85))
            m.sessions = len(ds.usable)
        self.metrics = m
        return self

    def live(self, session, profile, energy=None):
        run = self._run(session, profile, None, self.tau, self.ratio, self.noise)
        if not run:
            return None
        _ts, x, mu = run[-1]
        x = max(x, MIN_POWER)
        if energy:
            T = energy * 3600 / x
            for _ in range(30):
                T = energy * 3600 / max(self._average(x, mu, self.tau, T), MIN_POWER)
            power = energy * 3600 / T
        else:
            power = self._average(x, mu, self.tau, BACKTEST_T)
        return self._clamp(power)


def train_kalman(rate, now):
    ds = Dataset(rate, now)
    return KalmanPredictor().train(ds), ds.profile
