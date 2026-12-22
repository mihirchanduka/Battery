import math
import time

CHARGING = 1
DISCHARGING = 2
EMPTY = 3
FULLY_CHARGED = 4
PENDING_CHARGE = 5
PENDING_DISCHARGE = 6

DISCHARGE_STATES = {DISCHARGING, EMPTY, PENDING_DISCHARGE}


def state_class(state):
    if state in DISCHARGE_STATES:
        return 'discharging'
    if state == CHARGING:
        return 'charging'
    if state in (FULLY_CHARGED, PENDING_CHARGE):
        return 'idle'
    return None


TAU_SLOW = 2700

MAX_HOLD = 600
SESSION_BREAK = 3 * 3600
HORIZON = 3 * 3600
MIN_FUTURE = 15 * 60
POINT_EVERY = 300
RECENCY_HALF_LIFE = 7 * 86400


class Ewma:
    def __init__(self, tau):
        self.tau = tau
        self.value = None
        self.last = None

    def update(self, ts, v):
        if self.value is None:
            self.value = v
        else:
            dt = min(max(ts - self.last, 0), MAX_HOLD)
            a = 1.0 - math.exp(-dt / self.tau) if dt > 0 else 0.05
            self.value += a * (v - self.value)
        self.last = ts
        return self.value


def split_sessions(rate):
    sessions, cur = [], []
    for ts, v, s in rate:
        c = state_class(s)
        if c == 'discharging':
            if v <= 0.05:
                continue
            if cur and ts - cur[-1][0] > SESSION_BREAK:
                sessions.append(cur)
                cur = []
            cur.append((ts, v))
        elif c is not None:
            if cur:
                sessions.append(cur)
            cur = []
    if cur:
        sessions.append(cur)
    return sessions


def _bucket(ts):
    lt = time.localtime(ts)
    weekend = 1 if lt.tm_wday >= 5 else 0
    return weekend * 24 + lt.tm_hour


def _day(ts):
    lt = time.localtime(ts)
    return (lt.tm_year, lt.tm_yday)


class Profile:
    SHRINK = 1800.0

    def __init__(self, sessions):
        self.sum = [0.0] * 48
        self.dur = [0.0] * 48
        self.by_day = {}
        self._cache = {}
        for sess in sessions:
            for i, (ts, v) in enumerate(sess):
                end = sess[i + 1][0] if i + 1 < len(sess) else ts + 30
                d = min(max(end - ts, 0), MAX_HOLD)
                if d <= 0:
                    continue
                b = _bucket(ts)
                self.sum[b] += v * d
                self.dur[b] += d
                ds, dd = self.by_day.setdefault(_day(ts), ([0.0] * 48, [0.0] * 48))
                ds[b] += v * d
                dd[b] += d

    @property
    def hours(self):
        return sum(self.dur) / 3600

    def _arrays(self, exclude_day):
        if exclude_day in self.by_day:
            ds, dd = self.by_day[exclude_day]
            return ([a - b for a, b in zip(self.sum, ds)],
                    [a - b for a, b in zip(self.dur, dd)])
        return self.sum, self.dur

    def overall(self, exclude_day=None):
        key = ('overall', exclude_day)
        if key not in self._cache:
            s, d = self._arrays(exclude_day)
            td = sum(d)
            self._cache[key] = sum(s) / td if td > 60 else None
        return self._cache[key]

    def typical(self, ts, exclude_day=None):
        key = (_bucket(ts), exclude_day)
        if key not in self._cache:
            self._cache[key] = self._typical(ts, exclude_day)
        return self._cache[key]

    def _typical(self, ts, exclude_day):
        s, d = self._arrays(exclude_day)
        td = sum(d)
        if td <= 60:
            return None
        mean = sum(s) / td
        b = _bucket(ts)
        weekend, hour = divmod(b, 24)
        S = D = 0.0
        for wk in (0, 1):
            wk_w = 1.0 if wk == weekend else 0.3
            for off, w in ((0, 1.0), (-1, 0.5), (1, 0.5), (-2, 0.25), (2, 0.25)):
                bb = wk * 24 + (hour + off) % 24
                S += s[bb] * w * wk_w
                D += d[bb] * w * wk_w
        return (S + mean * self.SHRINK) / (D + self.SHRINK)


def _future_average(sess, i, ts):
    stop = ts + HORIZON
    S = D = 0.0
    for j in range(i, len(sess)):
        t0, v = sess[j]
        if t0 >= stop:
            break
        t1 = sess[j + 1][0] if j + 1 < len(sess) else t0 + 30
        t1 = min(t1, t0 + MAX_HOLD, stop)
        if t1 > t0:
            S += v * (t1 - t0)
            D += t1 - t0
    return (S / D, D) if D > 0 else (None, 0)


def _weighted_quantile(pairs, q):
    pairs = sorted(pairs)
    total = sum(w for _, w in pairs)
    acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= q * total:
            return v
    return pairs[-1][0] if pairs else None


class ChargeModel:
    def __init__(self):
        self.spp = [None] * 101
        self.points = 0

    def train(self, charge, now=None):
        now = now or time.time()
        samples = {p: [] for p in range(101)}
        for (t0, p0, s0), (t1, p1, s1) in zip(charge, charge[1:]):
            if s1 != CHARGING or s0 not in (CHARGING, PENDING_CHARGE, DISCHARGING):
                continue
            dp, dt = p1 - p0, t1 - t0
            if dp < 0.5 or dt <= 0 or dt > 3600 or dp > 10:
                continue
            r = 0.5 ** ((now - t1) / (14 * 86400))
            for p in range(int(round(p0)), int(round(p1))):
                if 0 <= p <= 100:
                    samples[p].append((dt / dp, r))
        self.points = 0
        raw = [None] * 101
        for p, pairs in samples.items():
            if len(pairs) >= 2:
                raw[p] = _weighted_quantile(pairs, 0.5)
                self.points += len(pairs)
        for p in range(101):
            if raw[p] is None:
                self.spp[p] = None
                continue
            near = [raw[q] for q in range(max(0, p - 2), min(100, p + 2) + 1)
                    if raw[q] is not None]
            self.spp[p] = sum(near) / len(near)
        return self

    @staticmethod
    def _taper(p):
        return 1.0 if p < 80 else max(0.12, (100 - p) / 20)

    def time_to(self, pct, target, rate_w, energy_full):
        if target <= pct:
            return 0.0
        e_pct = energy_full / 100 * 3600
        start = int(pct)
        if rate_w and rate_w > 0.3:
            r_cc = rate_w / self._taper(pct)
            physics = [e_pct / (r_cc * self._taper(p + 0.5)) for p in range(101)]
        else:
            physics = None

        scale = 1.0
        ref = self.spp[min(max(start, 0), 100)]
        if ref and physics:
            scale = min(max(physics[start] / ref, 0.3), 3.0)

        total = 0.0
        for p in range(start, int(math.ceil(target))):
            frac = 1.0
            if p == start:
                frac = 1 - (pct - start)
            if p + 1 > target:
                frac = min(frac, target - p)
            learned = self.spp[p]
            if learned is not None:
                sec = learned * scale
            elif physics:
                sec = physics[p]
            else:
                return None
            total += sec * frac
        return total
