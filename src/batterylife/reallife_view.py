import time

from gi.repository import Adw, Gtk

from .charts import RuntimeChart
from .util import format_duration

CHART_SESSIONS = 14
LIST_SESSIONS = 10


def _value_row(title, subtitle=None):
    row = Adw.ActionRow(title=title, subtitle=subtitle or '')
    label = Gtk.Label(xalign=1)
    label.add_css_class('dim-label')
    label.add_css_class('numeric')
    row.add_suffix(label)
    row.value = label
    return row


class RealLifeSection(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._list_key = None

        title = Gtk.Label(label='Real Battery Life', xalign=0)
        title.add_css_class('heading')
        self.append(title)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class('card')
        card.add_css_class('chart-card')
        self.runtime_label = Gtk.Label(xalign=0)
        self.runtime_label.add_css_class('metric-value')
        self.runtime_sub = Gtk.Label(xalign=0, wrap=True, margin_bottom=10)
        self.runtime_sub.add_css_class('dim-label')
        self.chart = RuntimeChart()
        for w in (self.runtime_label, self.runtime_sub, self.chart):
            card.append(w)
        self.append(card)

        group = Adw.PreferencesGroup()
        self.row_complete = _value_row('Complete Runs')
        self.row_trend = _value_row('Trend')
        self.row_suspend = _value_row('Suspend Drain')
        self.list_row = Adw.ExpanderRow(title='Recent Discharges')
        self._list_children = []
        for row in (self.row_complete, self.row_trend,
                    self.row_suspend, self.list_row):
            group.add(row)
        self.append(group)

    def update(self, discharges, summary):
        counted = [d for d in discharges if d.counts or d.ongoing]
        if summary.full_runtime:
            self.runtime_label.set_visible(True)
            self.runtime_label.set_label(format_duration(summary.full_runtime))
            n = summary.sessions
            self.runtime_sub.set_label(
                f'Per full charge over {n} discharge{"s" if n != 1 else ""}')
        else:
            self.runtime_label.set_visible(False)
            self.runtime_sub.set_label('Needs a 10%+ discharge')
        self.chart.set_data(
            [d for d in counted if d.full_runtime][-CHART_SESSIONS:], summary.full_runtime)

        runs = summary.complete_runs or []
        self.row_complete.set_visible(bool(runs))
        if runs:
            last = runs[-1]
            self.row_complete.value.set_label(
                f'{len(runs)} (last {format_duration(last.awake_secs)})')

        self.row_trend.set_visible(summary.trend is not None)
        if summary.trend is not None:
            t = summary.trend * 100
            self.row_trend.value.set_label(
                'Stable' if abs(t) < 3 else f'{t:+.0f}%')

        self.row_suspend.set_visible(summary.suspend_pct_per_hour is not None)
        if summary.suspend_pct_per_hour is not None:
            self.row_suspend.value.set_label(f'{summary.suspend_pct_per_hour:.1f}% / hr')

        self._update_list(counted[-LIST_SESSIONS:][::-1])

    def _update_list(self, items):
        self.list_row.set_visible(bool(items))
        key = tuple((d.start_ts, d.end_ts) for d in items)
        if key == self._list_key:
            return
        self._list_key = key
        for child in self._list_children:
            self.list_row.remove(child)
        self._list_children = []
        for d in items:
            day = time.strftime('%a %-d %b', time.localtime(d.start_ts))
            title = f'{day}, {d.start_pct:.0f}% → {d.end_pct:.0f}%'
            if d.ongoing:
                title += ' (now)'
            sub = f'{format_duration(d.awake_secs)} awake'
            if d.suspend_pct >= 1:
                sub += f', {d.suspend_pct:.0f}% suspended'
            row = Adw.ActionRow(title=title, subtitle=sub)
            label = Gtk.Label(
                label=(format_duration(d.awake_secs) if d.complete
                       else f'≈ {format_duration(d.full_runtime)}'))
            label.add_css_class('numeric')
            if d.complete:
                label.set_tooltip_text('Complete run')
                label.add_css_class('success')
            else:
                label.add_css_class('dim-label')
                label.set_tooltip_text('Scaled to a full charge')
            row.add_suffix(label)
            self.list_row.add_row(row)
            self._list_children.append(row)
