import threading
import time

from gi.repository import Adw, Gio, GLib, Gtk

from . import stats, tracker
from .charts import DailyChart, LevelChart, PowerChart
from .estimator import Estimator
from .model import ChargeModel
from .power import find_battery, find_power_profile
from .predictors import train_kalman
from .reallife_view import RealLifeSection
from .store import HistoryStore
from .util import format_duration, format_end_time, format_power

TICK_SECONDS = 15
RECORD_SECONDS = 120
SYNC_SECONDS = 300
TRAIN_DAYS = 60


def _value_row(title, subtitle=None):
    row = Adw.ActionRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    label = Gtk.Label(xalign=1)
    label.add_css_class('dim-label')
    label.add_css_class('numeric')
    row.add_suffix(label)
    row.value = label
    return row


class BatteryWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title='Battery',
                         default_width=460, default_height=760)
        self.set_size_request(360, 360)

        self.store = HistoryStore()
        self.estimator = Estimator()
        self.battery = None
        self.power_profile = None
        self._training = False
        self._charge_cache = []
        self._rate_cache = []
        self._discharges = []
        self._summary = tracker.Summary(complete_runs=[])

        self._build_ui()
        self._connect_battery()

    def _build_ui(self):
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title='Battery'))
        menu = Gtk.Builder.new_from_string('''
<interface><menu id="menu"><section>
  <item><attribute name="label">_Refresh</attribute><attribute name="action">win.refresh</attribute></item>
  <item><attribute name="label">_About Battery</attribute><attribute name="action">app.about</attribute></item>
</section></menu></interface>''', -1).get_object('menu')
        header.pack_end(Gtk.MenuButton(icon_name='open-menu-symbolic',
                                       menu_model=menu,
                                       tooltip_text='Main Menu',
                                       primary=True))
        toolbar.add_top_bar(header)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        toolbar.set_content(self.stack)
        self.set_content(toolbar)

        self.stack.add_named(Adw.StatusPage(
            icon_name='battery-missing-symbolic',
            title='No Battery Found',
            description='No laptop battery reported by UPower.'),
            'empty')

        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        clamp = Adw.Clamp(maximum_size=540, tightening_threshold=420)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                       margin_top=18, margin_bottom=24,
                       margin_start=12, margin_end=12)
        clamp.set_child(page)
        scroller.set_child(clamp)
        self.stack.add_named(scroller, 'content')

        page.append(self._build_hero())
        page.append(self._build_history())
        page.append(self._build_details())
        self.reallife_section = RealLifeSection()
        page.append(self.reallife_section)
        page.append(self._build_health())

        refresh = Gio.SimpleAction.new('refresh', None)
        refresh.connect('activate', lambda *_: self.sync(force=True))
        self.add_action(refresh)

    def _build_hero(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                      margin_top=12, margin_bottom=6)
        self.percent_label = Gtk.Label(label='')
        self.percent_label.add_css_class('hero-percent')
        self.estimate_label = Gtk.Label(label='Calculating…', wrap=True,
                                        justify=Gtk.Justification.CENTER)
        self.estimate_label.add_css_class('hero-estimate')
        self.basis_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.basis_label.add_css_class('dim-label')
        self.level = Gtk.LevelBar(min_value=0, max_value=100,
                                  margin_top=14, margin_start=24, margin_end=24)
        for name in ('low', 'high', 'full'):
            self.level.remove_offset_value(name)
        self.level.add_css_class('battery-level')
        for w in (self.percent_label, self.estimate_label, self.basis_label, self.level):
            box.append(w)
        return box

    def _build_history(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        top = Gtk.Box(spacing=12)
        title = Gtk.Label(label='Usage History', xalign=0, hexpand=True)
        title.add_css_class('heading')
        top.append(title)
        self.range_toggle = Adw.ToggleGroup()
        self.range_toggle.add(Adw.Toggle(label='24 Hours', name='day'))
        self.range_toggle.add(Adw.Toggle(label='10 Days', name='week'))
        self.range_toggle.set_active_name('day')
        self.range_toggle.add_css_class('round')
        top.append(self.range_toggle)
        box.append(top)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class('card')
        card.add_css_class('chart-card')
        self.chart_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                                     vhomogeneous=False, interpolate_size=True)
        card.append(self.chart_stack)

        day = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        day.append(self._caption('Battery Level'))
        self.level_chart = LevelChart()
        day.append(self.level_chart)
        day.append(self._caption('Power Draw', top=12))
        self.power_chart = PowerChart()
        day.append(self.power_chart)
        self.chart_stack.add_named(day, 'day')

        week = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        week.append(self._caption('Battery Used per Day'))
        self.daily_chart = DailyChart()
        week.append(self.daily_chart)
        self.daily_summary = Gtk.Label(xalign=0, wrap=True, margin_top=6)
        self.daily_summary.add_css_class('dim-label')
        self.daily_summary.add_css_class('caption')
        week.append(self.daily_summary)
        self.chart_stack.add_named(week, 'week')

        self.range_toggle.connect(
            'notify::active-name',
            lambda t, _p: self.chart_stack.set_visible_child_name(t.get_active_name()))
        box.append(card)
        return box

    @staticmethod
    def _caption(text, top=0):
        label = Gtk.Label(label=text, xalign=0, margin_top=top)
        label.add_css_class('caption-heading')
        label.add_css_class('dim-label')
        return label

    def _build_details(self):
        group = Adw.PreferencesGroup(title='Details')
        self.row_range = _value_row('Likely Range')
        self.row_awake = _value_row('On Battery')
        self.row_now = _value_row('Power Draw')
        self.row_typical = _value_row('Typical at This Hour')
        self.row_profile = _value_row('Power Profile')
        for row in (self.row_range, self.row_awake, self.row_now,
                    self.row_typical, self.row_profile):
            group.add(row)
        return group

    def _build_health(self):
        self.health_group = Adw.PreferencesGroup(title='Battery Health')
        self.row_capacity = _value_row('Maximum Capacity')
        self.row_cycles = _value_row('Cycle Count')
        self.row_energy = _value_row('Full Capacity')
        self.row_limit = _value_row('Charge Limit')
        self.row_temp = _value_row('Temperature')
        for row in (self.row_capacity, self.row_cycles, self.row_energy,
                    self.row_limit, self.row_temp):
            self.health_group.add(row)
        return self.health_group

    def _connect_battery(self):
        try:
            self.battery = find_battery()
        except GLib.Error:
            self.battery = None
        if self.battery is None:
            self.stack.set_visible_child_name('empty')
            return
        self.stack.set_visible_child_name('content')
        self.battery.connect('changed', lambda *_: self.refresh())
        self.power_profile = find_power_profile()
        if self.power_profile is not None:
            self.power_profile.connect('changed', lambda *_: self.refresh())
        self.sync(days=TRAIN_DAYS)
        GLib.timeout_add_seconds(TICK_SECONDS, self._on_tick)
        GLib.timeout_add_seconds(RECORD_SECONDS, self._on_record)
        GLib.timeout_add_seconds(SYNC_SECONDS, self._on_sync)

    def _on_tick(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def _on_record(self):
        snap = self.battery.snapshot()
        now = int(time.time())
        self.store.add('charge', [(now, snap.percentage, snap.state)])
        self.store.add('rate', [(now, snap.energy_rate, snap.state)])
        return GLib.SOURCE_CONTINUE

    def _on_sync(self):
        self.sync()
        return GLib.SOURCE_CONTINUE

    def sync(self, days=1, force=False):
        if self.battery is None:
            return
        if force:
            days = TRAIN_DAYS
        for kind in ('charge', 'rate'):
            rows = self.battery.history(kind, days * 86400)
            if rows:
                self.store.add(kind, rows)
        self.store.prune()
        since = time.time() - TRAIN_DAYS * 86400
        self._charge_cache = self.store.get('charge', since)
        self._rate_cache = self.store.get('rate', since)
        self._update_discharges()
        self.refresh()
        self._train_async()

    def _update_discharges(self):
        now = time.time()
        fresh = tracker.find_discharges(self._charge_cache, now, self._rate_cache)
        self.store.save_discharges(fresh)
        self._discharges = tracker.merge_with_saved(fresh, self.store.load_discharges())
        self._summary = tracker.summarise(self._discharges, now)

    def _train_async(self):
        if self._training:
            return
        self._training = True
        charge, rate = list(self._charge_cache), list(self._rate_cache)

        def work():
            kalman, profile = train_kalman(rate, time.time())
            chg = ChargeModel().train(charge)
            GLib.idle_add(done, kalman, profile, chg)

        def done(kalman, profile, chg):
            self._training = False
            self.estimator.set_models(kalman, profile, chg)
            self.refresh()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    def refresh(self):
        if self.battery is None:
            return
        snap = self.battery.snapshot()
        now = time.time()
        est = self.estimator.update(snap, self._charge_cache, self._rate_cache, now)
        self._update_hero(snap, est, now)
        self._update_details(snap, est, now)
        self.reallife_section.update(self._discharges, self._summary)
        self._update_health(snap)
        self._update_charts(snap, now)

    def _update_hero(self, snap, est, now):
        self.percent_label.set_label(f'{snap.percentage:.0f}%')
        self.level.set_value(snap.percentage)
        for cls in ('charging', 'low'):
            self.level.remove_css_class(cls)
        if est.kind in ('charging', 'full', 'hold'):
            self.level.add_css_class('charging')
        elif snap.percentage <= 20:
            self.level.add_css_class('low')

        target = f'{est.target:.0f}%'
        if est.kind == 'discharging':
            text = f'{format_duration(est.seconds)} remaining'
            basis = (f'Empty around {format_end_time(now, est.seconds)}'
                     if self.estimator.trained else 'Learning your usage…')
        elif est.kind == 'charging':
            goal = 'full' if est.target >= 100 else target
            text = f'{format_duration(est.seconds)} until {goal}'
            parts = [f'Full around {format_end_time(now, est.seconds)}'
                     if est.target >= 100 else f'{target} around {format_end_time(now, est.seconds)}']
            if est.power:
                parts.append(format_power(est.power))
            basis = ', '.join(parts)
        elif est.kind == 'full':
            text, basis = 'Fully Charged', ''
        elif est.kind == 'hold':
            text = 'Not Charging'
            basis = f'Charge limit reached ({target})' if est.target < 100 else ''
        elif est.kind == 'calculating':
            text, basis = 'Calculating…', ''
        else:
            text, basis = 'Battery State Unknown', ''
        self.estimate_label.set_label(text)
        self.basis_label.set_label(basis)
        self.basis_label.set_visible(bool(basis))

    def _update_details(self, snap, est, now):
        d = est.detail or {}
        has_time = est.seconds is not None and est.kind in ('discharging', 'charging')

        self.row_range.set_visible(has_time and est.low is not None)
        if has_time and est.low is not None:
            self.row_range.value.set_label(
                f'{format_duration(est.low)} to {format_duration(est.high)}')

        discharging = est.kind in ('discharging', 'calculating')
        ongoing = next((x for x in reversed(self._discharges) if x.ongoing), None)
        if discharging and ongoing is not None:
            tail = min(max(now - ongoing.end_ts, 0), tracker.SUSPEND_GAP)
            awake = ongoing.awake_secs + tail
            self.row_awake.set_visible(awake >= 60)
            if awake >= 60:
                self.row_awake.value.set_label(format_duration(awake))
                sub = f'From {ongoing.start_pct:.0f}%'
                if ongoing.suspend_secs >= 600:
                    sub += f', {format_duration(ongoing.suspend_secs)} suspended'
                self.row_awake.set_subtitle(sub)
        else:
            self.row_awake.set_visible(False)

        mode = 'charging' if est.kind == 'charging' else 'discharging'
        self.row_now.set_title('Charge Power' if mode == 'charging' else 'Power Draw')
        self.row_now.value.set_label(format_power(snap.energy_rate or d.get('instant')))
        if est.kind in ('discharging', 'charging', 'calculating'):
            live_rate = self._rate_cache + [(now, snap.energy_rate, snap.state)]
            avg_w, peak_w = stats.session_power(live_rate, now, mode)
            self.row_now.set_subtitle(
                f'Avg {format_power(avg_w)}, peak {format_power(peak_w)}'
                if avg_w is not None else '')
        else:
            self.row_now.set_subtitle('')

        self.row_typical.set_visible(discharging and d.get('hourly') is not None)
        self.row_typical.value.set_label(format_power(d.get('hourly')))

        profile = self.power_profile.active if self.power_profile else None
        self.row_profile.set_visible(bool(profile))
        if profile:
            self.row_profile.value.set_label(profile)

    def _update_health(self, snap):
        desc = ', '.join(p for p in (
            ' '.join(p for p in (snap.vendor, snap.model) if p).strip(),
            snap.technology_name) if p)
        self.health_group.set_description(desc or None)

        health = snap.health
        if health:
            suffix = '' if health >= 80 else ' (Service Recommended)'
            self.row_capacity.value.set_label(f'{health:.0f}%{suffix}')
        else:
            self.row_capacity.value.set_label('Unknown')

        self.row_cycles.set_visible(snap.cycles > 0)
        self.row_cycles.value.set_label(str(snap.cycles))

        has_energy = bool(snap.energy_full and snap.energy_full_design)
        self.row_energy.set_visible(has_energy)
        if has_energy:
            self.row_energy.value.set_label(
                f'{snap.energy_full:.1f} / {snap.energy_full_design:.1f} Wh')

        self.row_limit.set_visible(snap.threshold_supported)
        self.row_limit.value.set_label(
            f'{snap.threshold_end}%' if snap.threshold_enabled else 'Off')

        self.row_temp.set_visible(snap.temperature > 0)
        self.row_temp.value.set_label(f'{snap.temperature:.1f} °C')

    def _update_charts(self, snap, now):
        t0 = now - 86400
        self.level_chart.set_data(
            stats.level_series(self._charge_cache, t0, now, snap.percentage, snap.state),
            t0, now)
        rate = self._rate_cache + [(now, snap.energy_rate, snap.state)]
        self.power_chart.set_data(stats.power_buckets(rate, t0, now), t0, now)

        charge = self._charge_cache + [(now, snap.percentage, snap.state)]
        days = stats.daily_usage(charge, now)
        self.daily_chart.set_data(days)
        active = [d for d in days if d[1] > 0]
        if active:
            avg_pct = sum(d[1] for d in active) / len(active)
            avg_secs = sum(d[2] for d in active) / len(active)
            self.daily_summary.set_label(
                f'Average {avg_pct:.0f}%, {format_duration(avg_secs)} on battery')
        else:
            self.daily_summary.set_label('No battery use recorded yet')
