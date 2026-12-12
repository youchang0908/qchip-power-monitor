import csv
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

import power_log


DEVICE = dict(id='pm-first', name='功率计 A', amplification=10)
SECOND = dict(id='pm-second', name='功率计 B', amplification=0)
STAMP = 1796997600123


def until(check):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError('SQLite writer did not settle')


class PowerLogTests(unittest.TestCase):
    def test_first_sample_per_device_and_directory_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old, new = root / 'old', root / 'new'
            writer = power_log.PowerLog(str(old), False, 1, root)
            writer.start()
            try:
                self.assertFalse(old.exists())
                writer.configure(str(old), True, 1)
                until(lambda: writer.snapshot()['active'])
                writer.accept(DEVICE, STAMP, 100, 0.002, 0.0002, 'W')
                writer.accept(DEVICE, STAMP + 50, 100.05, 123, 12.3, 'W')
                writer.accept(SECOND, STAMP + 70, 100.07, -1e-9, -1e-9, 'W')
                writer.accept(DEVICE, STAMP + 1100, 101.1, 0.003, 0.0003, 'dBm')
                writer.configure(str(new), True, 1)
                until(lambda: writer.snapshot()['active'])
                writer.accept(DEVICE, STAMP + 1200, 101.2, 0.004, 0.0004, 'W')
                writer.configure(str(new), False, 1)
                writer.accept(DEVICE, STAMP + 4500, 104.5, 999, 99.9, 'W')
            finally:
                writer.shutdown()
            original = power_log.history_table(old, STAMP - 1, STAMP + 7000, DEVICE['id'], 0)
            moved = power_log.history_table(new, STAMP - 1, STAMP + 7000, DEVICE['id'], 0)
            self.assertEqual([row['power_w'] for row in original['rows']], [0.002, 0.003])
            self.assertEqual([row['power_w'] for row in moved['rows']], [0.004])
            self.assertEqual(writer.snapshot()['committed'], 4)
            self.assertEqual({device['id'] for device in power_log.catalog(old)['devices']}, {DEVICE['id'], SECOND['id']})
            output = power_log.export_csv(old, STAMP, STAMP + 1100, DEVICE['id'])
            row, = list(csv.DictReader(output.decode('utf-8-sig').splitlines()))
            self.assertTrue(row['time_utc8'].endswith('.123+08:00'))
            self.assertEqual((row['device_name'], float(row['raw_w']), float(row['amplification_db'])), (DEVICE['name'], 0.0002, 10))

    def test_decimation_preserves_extremes_and_session_breaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            values = [1e-6, 2e-6, 5e-6, -3e-9, 4e-6, 3e-6]
            for session, begin, readings in [('one', STAMP, values), ('two', STAMP + 2000, [0.1])]:
                db = power_log.open_writer(path)
                try:
                    with db:
                        db.executemany(f'INSERT INTO samples ({power_log.FIELDS}, session_id, interval_ms) VALUES (?,?,?,?,?,?,?,?,?)',
                                       [(begin + i * 10, DEVICE['id'], DEVICE['name'], value, value, 0, 'W', session, 0)
                                        for i, value in enumerate(readings)])
                finally:
                    db.close()
            paths = power_log.history_series(path, STAMP, STAMP + 3000, [DEVICE['id']], buckets=1)['series'][DEVICE['id']]
            self.assertEqual([[value for _, value in segment] for segment in paths], [[1e-6, 5e-6, -3e-9, 3e-6], [0.1]])

    def test_unrelated_sqlite_kept_and_simulation_fence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / power_log.DATABASE
            db = sqlite3.connect(path)
            db.execute('CREATE TABLE unrelated (data TEXT)')
            db.commit()
            db.close()
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                power_log.open_writer(root)
            with self.assertRaises(ValueError):
                power_log.catalog(root)
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(ValueError):
                power_log.validate_directory(str(root.parent), root)


if __name__ == '__main__':
    unittest.main()
