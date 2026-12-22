import time

from .model import MAX_HOLD, SESSION_BREAK, state_class


def level_series(charge, t0, now, live_pct, live_state):
    before = [c for c in charge if c[0] < t0]
    pts = [c for c in charge if t0 <= c[0] <= now]
    if before:
        ts, v, s = before[-1]
        pts.insert(0, (t0, v, s))
    pts.append((now, live_pct, live_state))
    return pts


def power_buckets(rate, t0, now, n=48):
    width = (now - t0) / n
    dis_s = [0.0] * n
    dis_d = [0.0] * n
    chg_d = [0.0] * n
    for i, (ts, v, s) in enumerate(rate):
        end = rate[i + 1][0] if i + 1 < len(rate) else now
        end = min(end, ts + MAX_HOLD, now)
        a, b = max(ts, t0), end
        c = state_class(s)
        while a < b:
            k = int((a - t0) // width)
            if k >= n:
                break
            seg_end = min(b, t0 + (k + 1) * width)
            d = seg_end - a
            if c == 'discharging' and v > 0.05:
                dis_s[k] += v * d
                dis_d[k] += d
            elif c == 'charging':
                chg_d[k] += d
            a = seg_end
    out = []
    for k in range(n):
        start = t0 + k * width
        watts = dis_s[k] / dis_d[k] if dis_d[k] > 60 else None
        out.append((start, start + width, watts, chg_d[k] / width))
    return out


def day_start(ts):
    lt = time.localtime(ts)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def daily_usage(charge, now, days=10):
    starts = []
    d = day_start(now)
    for _ in range(days):
        starts.append(d)
        d = day_start(d - 3600)
    starts.reverse()
    used = {s: 0.0 for s in starts}
    on_batt = {s: 0.0 for s in starts}
    for (t0, p0, s0), (t1, p1, s1) in zip(charge, charge[1:]):
        if state_class(s1) != 'discharging' or state_class(s0) == 'charging':
            continue
        day = day_start(t1)
        if day not in used:
            continue
        used[day] += max(0.0, p0 - p1)
        if t1 - t0 < 1800:
            on_batt[day] += t1 - t0
    return [(s, used[s], on_batt[s]) for s in starts]


def session_power(rate, now, mode):
    sess = []
    prev_ts = now
    for ts, v, s in reversed(rate):
        c = state_class(s)
        if c is None:
            continue
        if c != mode:
            break
        if prev_ts - ts > SESSION_BREAK:
            break
        if v > 0.05:
            sess.append((ts, v))
            prev_ts = ts
    if len(sess) < 2:
        return None, None
    sess.reverse()
    total_w = total_d = 0.0
    peak = 0.0
    for i, (ts, v) in enumerate(sess):
        end = sess[i + 1][0] if i + 1 < len(sess) else now
        d = min(max(end - ts, 0), MAX_HOLD)
        if d > 0:
            total_w += v * d
            total_d += d
        if v > peak:
            peak = v
    if total_d <= 0:
        return None, None
    return total_w / total_d, peak
