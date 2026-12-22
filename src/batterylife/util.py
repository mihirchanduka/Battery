import time


def format_duration(seconds, short=False):
    if seconds is None:
        return 'Unknown'
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return 'Less than a minute' if not short else '<1 min'
    h, m = divmod(minutes, 60)
    if h == 0:
        return f'{m} min'
    if h >= 24:
        d, h = divmod(h, 24)
        return f'{d} d {h} h'
    if m == 0:
        return f'{h} h'
    return f'{h} h {m} min' if not short else f'{h}:{m:02d}'


def format_clock(ts):
    return time.strftime('%H:%M', time.localtime(ts))


def format_power(watts):
    if watts is None:
        return 'Unknown'
    return f'{watts:.1f} W' if watts < 100 else f'{watts:.0f} W'


def format_end_time(now, seconds):
    end = now + seconds
    lt_now, lt_end = time.localtime(now), time.localtime(end)
    clock = format_clock(end)
    if lt_end.tm_yday == lt_now.tm_yday and lt_end.tm_year == lt_now.tm_year:
        return clock
    if seconds < 2 * 86400:
        return f'tomorrow {clock}'
    return time.strftime('%a %H:%M', lt_end)
