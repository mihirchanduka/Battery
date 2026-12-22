from dataclasses import dataclass

from gi.repository import Gio, GLib, GObject

UPOWER = 'org.freedesktop.UPower'
UPOWER_PATH = '/org/freedesktop/UPower'
DEVICE_IFACE = 'org.freedesktop.UPower.Device'
PROFILES_BUS = 'org.freedesktop.UPower.PowerProfiles'
PROFILES_PATH = '/org/freedesktop/UPower/PowerProfiles'
TYPE_BATTERY = 2

PROFILE_NAMES = {
    'power-saver': 'Power Saver',
    'balanced': 'Balanced',
    'performance': 'Performance',
}

TECHNOLOGY = {
    1: 'Lithium-ion',
    2: 'Lithium polymer',
    3: 'Lithium iron phosphate',
    4: 'Lead acid',
    5: 'Nickel cadmium',
    6: 'Nickel metal hydride',
}


@dataclass
class Snapshot:
    percentage: float = 0.0
    state: int = 0
    energy: float = 0.0
    energy_empty: float = 0.0
    energy_full: float = 0.0
    energy_full_design: float = 0.0
    energy_rate: float = 0.0
    voltage: float = 0.0
    temperature: float = 0.0
    cycles: int = -1
    capacity: float = 0.0
    vendor: str = ''
    model: str = ''
    technology: int = 0
    time_to_empty: int = 0
    time_to_full: int = 0
    threshold_supported: bool = False
    threshold_enabled: bool = False
    threshold_start: int = 0
    threshold_end: int = 100

    @property
    def charge_target(self):
        if self.threshold_supported and self.threshold_enabled \
                and 0 < self.threshold_end < 100:
            return float(self.threshold_end)
        return 100.0

    @property
    def full_energy(self):
        return self.energy_full or self.energy_full_design or 50.0

    @property
    def energy_remaining(self):
        if self.energy > 0:
            return max(0.0, self.energy - self.energy_empty)
        return self.percentage / 100 * self.full_energy

    @property
    def health(self):
        if self.energy_full > 0 and self.energy_full_design > 0:
            return min(100.0, self.energy_full / self.energy_full_design * 100)
        return self.capacity or None

    @property
    def technology_name(self):
        return TECHNOLOGY.get(self.technology, '')


_FIELDS = {
    'Percentage': 'percentage', 'State': 'state', 'Energy': 'energy',
    'EnergyEmpty': 'energy_empty', 'EnergyFull': 'energy_full',
    'EnergyFullDesign': 'energy_full_design', 'EnergyRate': 'energy_rate',
    'Voltage': 'voltage', 'Temperature': 'temperature',
    'ChargeCycles': 'cycles', 'Capacity': 'capacity', 'Vendor': 'vendor',
    'Model': 'model', 'Technology': 'technology',
    'TimeToEmpty': 'time_to_empty', 'TimeToFull': 'time_to_full',
    'ChargeThresholdSupported': 'threshold_supported',
    'ChargeThresholdEnabled': 'threshold_enabled',
    'ChargeStartThreshold': 'threshold_start',
    'ChargeEndThreshold': 'threshold_end',
}


class Battery(GObject.Object):
    __gsignals__ = {'changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, proxy):
        super().__init__()
        self.proxy = proxy
        self._pending = False
        proxy.connect('g-properties-changed', self._on_props_changed)

    def _on_props_changed(self, *_):
        if not self._pending:
            self._pending = True
            GLib.idle_add(self._emit_changed)

    def _emit_changed(self):
        self._pending = False
        self.emit('changed')
        return GLib.SOURCE_REMOVE

    def snapshot(self):
        snap = Snapshot()
        for prop, attr in _FIELDS.items():
            v = self.proxy.get_cached_property(prop)
            if v is not None:
                setattr(snap, attr, v.unpack())
        return snap

    def history(self, kind, timespan, resolution=100000):
        try:
            res = self.proxy.call_sync(
                'GetHistory',
                GLib.Variant('(suu)', (kind, int(timespan), resolution)),
                Gio.DBusCallFlags.NONE, 5000, None)
        except GLib.Error:
            return []
        return sorted((int(t), float(v), int(s)) for t, v, s in res.unpack()[0])


def find_battery():
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    res = bus.call_sync(UPOWER, UPOWER_PATH, UPOWER, 'EnumerateDevices',
                        None, GLib.VariantType('(ao)'),
                        Gio.DBusCallFlags.NONE, 5000, None)
    candidates = []
    for path in res.unpack()[0]:
        proxy = Gio.DBusProxy.new_sync(bus, Gio.DBusProxyFlags.NONE, None,
                                       UPOWER, path, DEVICE_IFACE, None)

        def prop(name, default=None):
            v = proxy.get_cached_property(name)
            return v.unpack() if v is not None else default

        if prop('Type') == TYPE_BATTERY and prop('PowerSupply', False):
            candidates.append((not prop('IsPresent', True), path, proxy))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]))
    return Battery(candidates[0][2])


class PowerProfile(GObject.Object):
    __gsignals__ = {'changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, proxy):
        super().__init__()
        self.proxy = proxy
        proxy.connect('g-properties-changed', lambda *_: self.emit('changed'))

    @property
    def active(self):
        v = self.proxy.get_cached_property('ActiveProfile')
        if v is None:
            return None
        key = v.unpack()
        return PROFILE_NAMES.get(key, key.replace('-', ' ').title())


def find_power_profile():
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        proxy = Gio.DBusProxy.new_sync(bus, Gio.DBusProxyFlags.NONE, None,
                                       PROFILES_BUS, PROFILES_PATH,
                                       PROFILES_BUS, None)
        if proxy.get_cached_property('ActiveProfile') is None:
            return None
        return PowerProfile(proxy)
    except GLib.Error:
        return None
