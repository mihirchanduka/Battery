conf = configuration_data()
conf.set('PYTHON', py.full_path())
conf.set('VERSION', meson.project_version())
conf.set('pkgdatadir', pkgdatadir)

configure_file(
  input: 'batterylife.in',
  output: 'batterylife',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'r-xr-xr-x',
)

install_data(
  'batterylife/__init__.py',
  'batterylife/charts.py',
  'batterylife/estimator.py',
  'batterylife/main.py',
  'batterylife/model.py',
  'batterylife/power.py',
  'batterylife/predictors.py',
  'batterylife/reallife_view.py',
  'batterylife/stats.py',
  'batterylife/store.py',
  'batterylife/tracker.py',
  'batterylife/util.py',
  'batterylife/window.py',
  install_dir: moduledir,
)
