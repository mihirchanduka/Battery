import math
import time

from gi.repository import Adw, Gtk, Pango, PangoCairo

from .model import CHARGING
from .util import format_clock, format_duration


def _rgb(c):
    return (c.red, c.green, c.blue)


def _rounded_top(cr, x, y, w, h, r):
    r = min(r, w / 2, h)
    cr.new_sub_path()
    cr.move_to(x, y + h)
    cr.line_to(x, y + r)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.arc(x + w - r, y + r, r, 1.5 * math.pi, 2 * math.pi)
    cr.line_to(x + w, y + h)
    cr.close_path()


class _Chart(Gtk.DrawingArea):
    PAD_L, PAD_R, PAD_T, PAD_B = 2, 40, 8, 22

    def __init__(self, height):
        super().__init__()
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)
        self.set_has_tooltip(True)
        self.connect('query-tooltip', self._on_query_tooltip)
        self.hover_x = None
        motion = Gtk.EventControllerMotion()
        motion.connect('motion', self._on_motion)
        motion.connect('leave', self._on_leave)
        self.add_controller(motion)
        sm = Adw.StyleManager.get_default()
        sm.connect('notify::dark', lambda *_: self.queue_draw())
        sm.connect('notify::accent-color-rgba', lambda *_: self.queue_draw())

    def _on_motion(self, _ctl, x, _y):
        self.hover_x = x
        self.queue_draw()

    def _on_leave(self, _ctl):
        self.hover_x = None
        self.queue_draw()

    def _on_query_tooltip(self, _w, x, y, _kbd, tooltip):
        text = self.tooltip_for(x, y)
        if not text:
            return False
        tooltip.set_text(text)
        return True

    def tooltip_for(self, x, y):
        return None

    def rect(self, w, h):
        return (self.PAD_L, self.PAD_T,
                max(1, w - self.PAD_L - self.PAD_R),
                max(1, h - self.PAD_T - self.PAD_B))

    def palette(self):
        sm = Adw.StyleManager.get_default()
        fg = _rgb(self.get_color())
        accent = _rgb(sm.get_accent_color_rgba())
        green = (0.20, 0.82, 0.48) if sm.get_dark() else (0.15, 0.64, 0.41)
        return fg, accent, green

    def text(self, cr, s, x, y, fg, halign=0.0, valign=0.0, alpha=0.55, bold=False):
        layout = PangoCairo.create_layout(cr)
        fd = self.get_pango_context().get_font_description().copy()
        fd.set_size(int(8 * Pango.SCALE))
        if bold:
            fd.set_weight(Pango.Weight.BOLD)
        layout.set_font_description(fd)
        layout.set_text(s, -1)
        _ink, logical = layout.get_pixel_extents()
        cr.move_to(x - logical.width * halign, y - logical.height * valign)
        cr.set_source_rgba(*fg, alpha)
        PangoCairo.show_layout(cr, layout)

    def grid(self, cr, x, y, w, h, fracs, labels, fg):
        cr.set_line_width(1)
        for f, label in zip(fracs, labels):
            yy = round(y + h * (1 - f)) + 0.5
            cr.set_source_rgba(*fg, 0.10 if f > 0 else 0.18)
            cr.set_dash([] if f == 0 else [2, 3])
            cr.move_to(x, yy)
            cr.line_to(x + w, yy)
            cr.stroke()
            self.text(cr, label, x + w + 6, yy, fg, valign=0.5)
        cr.set_dash([])

    def time_axis(self, cr, x, y, w, h, t0, t1, fg, every_h=6):
        lt = time.localtime(t0)
        t = t0 - lt.tm_min * 60 - lt.tm_sec + 3600
        while t < t1:
            hour = time.localtime(t).tm_hour
            if hour % every_h == 0:
                xx = x + (t - t0) / (t1 - t0) * w
                cr.set_source_rgba(*fg, 0.08)
                cr.move_to(round(xx) + 0.5, y)
                cr.line_to(round(xx) + 0.5, y + h)
                cr.stroke()
                self.text(cr, format_clock(t), xx, y + h + 5, fg, halign=0.5)
            t += 3600

    def empty(self, cr, w, h, fg, message):
        self.text(cr, message, w / 2, h / 2, fg, halign=0.5, valign=0.5, alpha=0.45)


class LevelChart(_Chart):
    def __init__(self):
        super().__init__(150)
        self.points = []
        self.t0 = self.t1 = 0

    def set_data(self, points, t0, t1):
        self.points, self.t0, self.t1 = points, t0, t1
        self.queue_draw()

    def _value_at(self, t):
        pts = self.points
        for (ta, pa, _), (tb, pb, sb) in zip(pts, pts[1:]):
            if ta <= t <= tb:
                f = (t - ta) / (tb - ta) if tb > ta else 0
                return pa + (pb - pa) * f, sb
        return None

    def _time_at(self, x):
        w = self.get_width()
        px, _py, pw, _ph = self.rect(w, self.get_height())
        if not (px <= x <= px + pw) or self.t1 <= self.t0:
            return None
        return self.t0 + (x - px) / pw * (self.t1 - self.t0)

    def tooltip_for(self, x, y):
        t = self._time_at(x)
        v = self._value_at(t) if t else None
        if v is None:
            return None
        pct, state = v
        suffix = ', charging' if state == CHARGING else ''
        return f'{format_clock(t)}, {pct:.0f}%{suffix}'

    def _draw(self, _area, cr, w, h):
        fg, accent, green = self.palette()
        x, y, pw, ph = self.rect(w, h)
        self.grid(cr, x, y, pw, ph, (0, 0.5, 1), ('0%', '50%', '100%'), fg)
        if self.t1 <= self.t0:
            return
        self.time_axis(cr, x, y, pw, ph, self.t0, self.t1, fg)
        pts = self.points
        if len(pts) < 2:
            self.empty(cr, w, h, fg, 'Collecting history…')
            return

        def X(t):
            return x + (t - self.t0) / (self.t1 - self.t0) * pw

        def Y(p):
            return y + ph * (1 - max(0, min(100, p)) / 100)

        base = y + ph
        runs = []
        for a, b in zip(pts, pts[1:]):
            charging = b[2] == CHARGING
            if runs and runs[-1][0] == charging:
                runs[-1][1].append(b)
            else:
                runs.append((charging, [a, b]))
        cr.set_line_width(2)
        cr.set_line_cap(1)
        cr.set_line_join(1)
        for charging, run in runs:
            col = green if charging else accent
            cr.move_to(X(run[0][0]), base)
            for t, p, _ in run:
                cr.line_to(X(t), Y(p))
            cr.line_to(X(run[-1][0]), base)
            cr.close_path()
            cr.set_source_rgba(*col, 0.20)
            cr.fill()
        for charging, run in runs:
            cr.set_source_rgb(*(green if charging else accent))
            cr.move_to(X(run[0][0]), Y(run[0][1]))
            for t, p, _ in run[1:]:
                cr.line_to(X(t), Y(p))
            cr.stroke()

        tl, pl, sl = pts[-1]
        cr.set_source_rgb(*(green if sl == CHARGING else accent))
        cr.arc(X(tl), Y(pl), 3.5, 0, 2 * math.pi)
        cr.fill()

        if self.hover_x is not None:
            t = self._time_at(self.hover_x)
            v = self._value_at(t) if t else None
            if v:
                hx = X(t)
                cr.set_source_rgba(*fg, 0.30)
                cr.set_line_width(1)
                cr.move_to(round(hx) + 0.5, y)
                cr.line_to(round(hx) + 0.5, base)
                cr.stroke()
                cr.set_source_rgb(*(green if v[1] == CHARGING else accent))
                cr.arc(hx, Y(v[0]), 4, 0, 2 * math.pi)
                cr.fill()


class PowerChart(_Chart):
    def __init__(self):
        super().__init__(90)
        self.buckets = []
        self.t0 = self.t1 = 0
        self.ymax = 10

    def set_data(self, buckets, t0, t1):
        self.buckets, self.t0, self.t1 = buckets, t0, t1
        peak = max([b[2] for b in buckets if b[2]] or [1])
        for step in (5, 10, 15, 20, 30, 40, 60, 80, 100, 150, 200):
            if peak <= step:
                self.ymax = step
                break
        else:
            self.ymax = math.ceil(peak / 50) * 50
        self.queue_draw()

    def _index_at(self, x):
        px, _py, pw, _ph = self.rect(self.get_width(), self.get_height())
        if not self.buckets or not (px <= x <= px + pw):
            return None
        return min(len(self.buckets) - 1, int((x - px) / pw * len(self.buckets)))

    def tooltip_for(self, x, y):
        i = self._index_at(x)
        if i is None:
            return None
        start, end, watts, chg = self.buckets[i]
        span = f'{format_clock(start)} to {format_clock(end)}'
        if watts:
            return f'{span}: {watts:.1f} W average' + (' (charged)' if chg > 0.3 else '')
        if chg > 0.1:
            return f'{span}: Charging'
        return f'{span}: No data'

    def _draw(self, _area, cr, w, h):
        fg, accent, green = self.palette()
        x, y, pw, ph = self.rect(w, h)
        half = self.ymax / 2
        self.grid(cr, x, y, pw, ph, (0, 0.5, 1),
                  ('0 W', f'{half:g} W', f'{self.ymax:g} W'), fg)
        if not self.buckets:
            return
        self.time_axis(cr, x, y, pw, ph, self.t0, self.t1, fg)
        n = len(self.buckets)
        slot = pw / n
        bw = max(1.5, slot - 2)
        hover = self._index_at(self.hover_x) if self.hover_x is not None else None
        for i, (_s, _e, watts, chg) in enumerate(self.buckets):
            bx = x + i * slot + (slot - bw) / 2
            if watts:
                bh = max(2, min(1, watts / self.ymax) * ph)
                _rounded_top(cr, bx, y + ph - bh, bw, bh, 2)
                alpha = 1.0 if hover == i else (0.85 if hover is None else 0.55)
                cr.set_source_rgba(*accent, alpha)
                cr.fill()
            if chg > 0.3:
                cr.set_source_rgba(*green, 0.9)
                cr.rectangle(bx, y + ph - 3, bw, 3)
                cr.fill()


class DailyChart(_Chart):
    def __init__(self):
        super().__init__(150)
        self.days = []
        self.ymax = 100

    def set_data(self, days):
        self.days = days
        peak = max([d[1] for d in days] or [0])
        self.ymax = max(100, math.ceil(peak / 50) * 50)
        self.queue_draw()

    def _index_at(self, x):
        px, _py, pw, _ph = self.rect(self.get_width(), self.get_height())
        if not self.days or not (px <= x <= px + pw):
            return None
        return min(len(self.days) - 1, int((x - px) / pw * len(self.days)))

    def tooltip_for(self, x, y):
        i = self._index_at(x)
        if i is None:
            return None
        start, used, secs = self.days[i]
        day = time.strftime('%A %-d %b', time.localtime(start))
        if used <= 0:
            return f'{day}: No battery use'
        return f'{day}: {used:.0f}% used, {format_duration(secs)} on battery'

    def _draw(self, _area, cr, w, h):
        fg, accent, _green = self.palette()
        x, y, pw, ph = self.rect(w, h)
        self.grid(cr, x, y, pw, ph, (0, 0.5, 1),
                  ('0%', f'{self.ymax // 2}%', f'{self.ymax}%'), fg)
        if not self.days:
            return
        n = len(self.days)
        slot = pw / n
        bw = min(22, slot * 0.6)
        hover = self._index_at(self.hover_x) if self.hover_x is not None else None
        for i, (start, used, _secs) in enumerate(self.days):
            cx = x + i * slot + slot / 2
            if used > 0:
                bh = max(2, used / self.ymax * ph)
                _rounded_top(cr, cx - bw / 2, y + ph - bh, bw, bh, 3)
                today = i == n - 1
                alpha = 1.0 if (hover == i or (hover is None and today)) else 0.6
                cr.set_source_rgba(*accent, alpha)
                cr.fill()
            label = time.strftime('%a', time.localtime(start))[:2]
            self.text(cr, label, cx, y + ph + 5, fg, halign=0.5,
                      alpha=0.8 if i == n - 1 else 0.55, bold=i == n - 1)



class RuntimeChart(_Chart):
    def __init__(self):
        super().__init__(140)
        self.items = []
        self.median = None
        self.ymax = 8 * 3600

    def set_data(self, discharges, median):
        self.items, self.median = discharges, median
        peak = max([d.full_runtime for d in discharges] + [median or 0, 3600])
        hours = math.ceil(peak / 3600 / 2) * 2
        self.ymax = max(2, hours) * 3600
        self.queue_draw()

    def _index_at(self, x):
        px, _py, pw, _ph = self.rect(self.get_width(), self.get_height())
        if not self.items or not (px <= x <= px + pw):
            return None
        return min(len(self.items) - 1, int((x - px) / pw * len(self.items)))

    def tooltip_for(self, x, y):
        i = self._index_at(x)
        if i is None:
            return None
        d = self.items[i]
        day = time.strftime('%a %-d %b', time.localtime(d.start_ts))
        kind = 'Complete run' if d.complete else 'Scaled to a full charge'
        now = ' (in progress)' if d.ongoing else ''
        return (f'{day}{now}: {d.start_pct:.0f}% → {d.end_pct:.0f}% in '
                f'{format_duration(d.awake_secs)}\n'
                f'{kind}: {format_duration(d.full_runtime)}')

    def _draw(self, _area, cr, w, h):
        fg, accent, green = self.palette()
        x, y, pw, ph = self.rect(w, h)
        hrs = self.ymax / 3600
        self.grid(cr, x, y, pw, ph, (0, 0.5, 1),
                  ('0 h', f'{hrs / 2:g} h', f'{hrs:g} h'), fg)
        n = len(self.items)
        if not n:
            self.empty(cr, w, h, fg, 'No discharges of 10% or more yet')
            return
        slot = pw / n
        bw = min(22, slot * 0.6)
        hover = self._index_at(self.hover_x) if self.hover_x is not None else None
        for i, d in enumerate(self.items):
            cx = x + i * slot + slot / 2
            bh = max(2, min(1, d.full_runtime / self.ymax) * ph)
            _rounded_top(cr, cx - bw / 2, y + ph - bh, bw, bh, 3)
            col = green if d.complete else accent
            if d.ongoing:
                cr.set_source_rgba(*col, 0.9)
                cr.set_line_width(1.5)
                cr.set_dash([3, 2])
                cr.stroke()
                cr.set_dash([])
            else:
                cr.set_source_rgba(*col, 1.0 if hover in (None, i) else 0.55)
                cr.fill()
            label = time.strftime('%a', time.localtime(d.start_ts))[:2]
            self.text(cr, label, cx, y + ph + 5, fg, halign=0.5)
        if self.median:
            my = round(y + ph * (1 - self.median / self.ymax)) + 0.5
            cr.set_source_rgba(*fg, 0.6)
            cr.set_line_width(1.5)
            cr.set_dash([5, 3])
            cr.move_to(x, my)
            cr.line_to(x + pw, my)
            cr.stroke()
            cr.set_dash([])
