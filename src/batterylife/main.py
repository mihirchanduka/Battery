import sys

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gdk, Gio, Gtk

from .window import BatteryWindow

APP_ID = 'io.github.mihirchanduka.Battery'

CSS = '''
.hero-percent {
  font-size: 64px;
  font-weight: 800;
  font-feature-settings: "tnum";
  letter-spacing: -2px;
}
.hero-estimate {
  font-size: 18px;
  font-weight: 700;
}
levelbar.battery-level trough {
  min-height: 10px;
  border-radius: 999px;
  padding: 0;
}
levelbar.battery-level block {
  min-height: 10px;
  border-radius: 999px;
}
levelbar.battery-level block.filled {
  background-color: var(--accent-bg-color);
}
levelbar.battery-level.charging block.filled {
  background-color: var(--success-bg-color);
}
levelbar.battery-level.low block.filled {
  background-color: var(--warning-bg-color);
}
.metric-value {
  font-size: 28px;
  font-weight: 800;
  font-feature-settings: "tnum";
}
.chart-card {
  padding: 14px 12px 10px 14px;
}
'''


class BatteryApplication(Adw.Application):
    def __init__(self, version):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.version = version
        self._add_action('about', self._on_about)
        self._add_action('quit', lambda *_: self.quit(), ['<Control>q'])
        self.set_accels_for_action('win.refresh', ['<Control>r'])
        self.set_accels_for_action('window.close', ['<Control>w'])

    def _add_action(self, name, callback, accels=None):
        action = Gio.SimpleAction.new(name, None)
        action.connect('activate', callback)
        self.add_action(action)
        if accels:
            self.set_accels_for_action(f'app.{name}', accels)

    def do_startup(self):
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        win = self.props.active_window or BatteryWindow(self)
        win.present()

    def _on_about(self, *_):
        about = Adw.AboutDialog(
            application_name='Battery',
            application_icon=APP_ID,
            developer_name='Battery Contributors',
            version=self.version,
            comments='Tracks your battery and predicts how long it will last, '
                     'using a model that learns from how you use your computer.',
            license_type=Gtk.License.GPL_3_0,
            issue_url='https://github.com/mihirchanduka/Battery/issues',
        )
        about.present(self.props.active_window)


def main(version='dev'):
    return BatteryApplication(version).run(sys.argv)
