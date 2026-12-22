import os
import sqlite3
import time

from gi.repository import GLib

KEEP_DAYS = 90


class HistoryStore:
    def __init__(self, path=None):
        if path is None:
            directory = os.path.join(GLib.get_user_data_dir(), 'batterylife')
            os.makedirs(directory, exist_ok=True)
            path = os.path.join(directory, 'history.sqlite')
        self.db = sqlite3.connect(path)
        with self.db:
            for table in ('charge', 'rate'):
                self.db.execute(
                    f'CREATE TABLE IF NOT EXISTS {table} ('
                    'ts INTEGER PRIMARY KEY, value REAL NOT NULL, '
                    'state INTEGER NOT NULL)')
            self.db.execute(
                'CREATE TABLE IF NOT EXISTS discharges ('
                'start_ts INTEGER PRIMARY KEY, end_ts INTEGER, start_pct REAL, '
                'end_pct REAL, awake_secs REAL, awake_pct REAL, '
                'suspend_secs REAL, suspend_pct REAL)')

    def save_discharges(self, discharges):
        with self.db:
            self.db.executemany(
                'INSERT OR REPLACE INTO discharges VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                [(d.start_ts, d.end_ts, d.start_pct, d.end_pct, d.awake_secs,
                  d.awake_pct, d.suspend_secs, d.suspend_pct)
                 for d in discharges if not d.ongoing])

    def load_discharges(self):
        return self.db.execute(
            'SELECT start_ts, end_ts, start_pct, end_pct, awake_secs, awake_pct, '
            'suspend_secs, suspend_pct FROM discharges ORDER BY start_ts').fetchall()

    def add(self, kind, rows):
        assert kind in ('charge', 'rate')
        with self.db:
            self.db.executemany(
                f'INSERT OR REPLACE INTO {kind} (ts, value, state) VALUES (?, ?, ?)',
                [(int(t), float(v), int(s)) for t, v, s in rows])

    def get(self, kind, since=0):
        assert kind in ('charge', 'rate')
        cur = self.db.execute(
            f'SELECT ts, value, state FROM {kind} WHERE ts >= ? ORDER BY ts',
            (int(since),))
        return cur.fetchall()

    def last_ts(self, kind):
        row = self.db.execute(f'SELECT MAX(ts) FROM {kind}').fetchone()
        return row[0] if row and row[0] else None

    def prune(self):
        cutoff = time.time() - KEEP_DAYS * 86400
        with self.db:
            for table in ('charge', 'rate'):
                self.db.execute(f'DELETE FROM {table} WHERE ts < ?', (cutoff,))

    def clear(self):
        with self.db:
            for table in ('charge', 'rate', 'discharges'):
                self.db.execute(f'DELETE FROM {table}')
