import bisect
from dataclasses import dataclass

from .model import state_class

SUSPEND_GAP = 600
MIN_USED = 10.0
MIN_AWAKE = 20 * 60
COMPLETE_START = 95.0
COMPLETE_END = 10.0


@dataclass
class Discharge:
    start_ts: int
    end_ts: int
    start_pct: float
    end_pct: float
    awake_secs: float = 0.0
    awake_pct: float = 0.0
    suspend_secs: float = 0.0
    suspend_pct: float = 0.0
    ongoing: bool = False

    @property
    def used(self):
        return max(0.0, self.start_pct - self.end_pct)

    @property
    def counts(self):
        return self.awake_pct >= MIN_USED and self.awake_secs >= MIN_AWAKE

    @property
    def complete(self):
        return self.start_pct >= COMPLETE_START and self.end_pct <= COMPLETE_END

    @property
    def secs_per_pct(self):
        return self.awake_secs / self.awake_pct if self.awake_pct > 0 else None

    @property
    def full_runtime(self):
        spp = self.secs_per_pct
        return spp * 100 if spp else None


def find_discharges(charge, now, rate=()):
    stamps = sorted({r[0] for r in rate} | {c[0] for c in charge})

    def suspended(a, b):
        i, j = bisect.bisect_left(stamps, a), bisect.bisect_right(stamps, b)
        pts = stamps[i:j]
        return any(y - x > SUSPEND_GAP for x, y in zip(pts, pts[1:]))

    out, cur, prev = [], None, None
    for ts, pct, state in charge:
        c = state_class(state)
        if c is None:
            continue
        if c != 'discharging':
            if cur:
                out.append(cur)
            cur, prev = None, (ts, pct)
            continue
        if cur is None:
            if prev and ts - prev[0] <= SUSPEND_GAP:
                cur = Discharge(prev[0], prev[0], prev[1], prev[1])
            else:
                cur = Discharge(ts, ts, pct, pct)
        dt, dp = ts - cur.end_ts, max(0.0, cur.end_pct - pct)
        if dt > SUSPEND_GAP and suspended(cur.end_ts, ts):
            cur.suspend_secs += dt
            cur.suspend_pct += dp
        else:
            cur.awake_secs += dt
            cur.awake_pct += dp
        cur.end_ts, cur.end_pct = ts, pct
        prev = (ts, pct)
    if cur:
        cur.ongoing = now - cur.end_ts <= SUSPEND_GAP
        out.append(cur)
    return out


def _weighted_median(pairs):
    pairs = sorted(pairs)
    total = sum(w for _, w in pairs)
    acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= total / 2:
            return v
    return None


@dataclass
class Summary:
    full_runtime: float = None
    secs_per_pct: float = None
    sessions: int = 0
    complete_runs: list = None
    trend: float = None
    suspend_pct_per_hour: float = None


def summarise(discharges, now, days=30):
    recent = [d for d in discharges
              if d.counts and not d.ongoing and d.end_ts >= now - days * 86400]
    s = Summary(complete_runs=[d for d in discharges if d.complete and not d.ongoing])
    if not recent:
        return s
    s.sessions = len(recent)
    s.secs_per_pct = _weighted_median([(d.secs_per_pct, d.awake_pct) for d in recent])
    s.full_runtime = s.secs_per_pct * 100
    if len(recent) >= 6:
        half = len(recent) // 2
        older = _weighted_median([(d.secs_per_pct, d.awake_pct) for d in recent[:half]])
        newer = _weighted_median([(d.secs_per_pct, d.awake_pct) for d in recent[half:]])
        s.trend = newer / older - 1 if older else None
    susp_s = sum(d.suspend_secs for d in discharges)
    if susp_s > 3600:
        s.suspend_pct_per_hour = sum(d.suspend_pct for d in discharges) / (susp_s / 3600)
    return s


def merge_with_saved(fresh, saved_rows):
    by_start = {row[0]: Discharge(*row) for row in saved_rows}
    for d in fresh:
        for k in [k for k, o in by_start.items()
                  if o.start_ts <= d.end_ts and d.start_ts <= o.end_ts]:
            del by_start[k]
    return sorted(list(by_start.values()) + list(fresh), key=lambda d: d.start_ts)
