"""SQLite history for successful Power Monitor samples."""

from collections import deque
from contextlib import closing, contextmanager
import csv
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
import re
import sqlite3
import threading
import time
from uuid import uuid4


DEFAULT_DIRECTORY = r'D:\QchipPM\log'
DATABASE = 'power-monitor.sqlite3'
APPLICATION_ID = 0x51504D31
SCHEMA_VERSION = 1
INTERVALS = (0, 1, 2, 5)
MAX_RANGE_MS = 7 * 86_400_000
MAX_EXPORT_ROWS = 100_000
PAGE_SIZE = 50
QUEUE_CAPACITY = 2048
DEVICE_ID = re.compile(r'pm-[a-zA-Z0-9_-]{1,40}')
LOCAL_TIME = timezone(timedelta(hours=8))
FIELDS = 'ts_ms, device_id, device_name, power_w, raw_w, amplification_db, source_unit'


def validate_directory(value, simulation_root=None):
    if not isinstance(value, str) or not value.strip() or len(value) > 1024 or any(ord(c) < 32 for c in value):
        raise ValueError('请输入有效的日志目录')
    path = Path(value.strip())
    if not path.is_absolute() or value.strip().startswith(('\\\\', '//')) or '..' in path.parts:
        raise ValueError('日志目录须为本机绝对路径')
    if simulation_root is not None:
        root = Path(simulation_root).resolve()
        files = (path / (DATABASE + suffix) for suffix in ('', '-wal', '-shm', '-journal'))
        if not path.resolve().is_relative_to(root) or any(not file.resolve().is_relative_to(root) for file in files):
            raise ValueError('模拟模式的日志须保存在模拟数据目录内')
    return str(path)


def open_writer(directory):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / DATABASE
    db = sqlite3.connect(path, timeout=2)
    try:
        db.execute('BEGIN IMMEDIATE')
        app_id = db.execute('PRAGMA application_id').fetchone()[0]
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if (app_id, version) == (0, 0) and not db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
            db.execute('''CREATE TABLE samples (
                id INTEGER PRIMARY KEY, ts_ms INTEGER NOT NULL, device_id TEXT NOT NULL,
                device_name TEXT NOT NULL, power_w REAL NOT NULL, raw_w REAL NOT NULL,
                amplification_db REAL NOT NULL, source_unit TEXT NOT NULL,
                session_id TEXT NOT NULL, interval_ms INTEGER NOT NULL)''')
            db.execute('CREATE INDEX samples_device_time ON samples(device_id, ts_ms, id)')
            db.execute('CREATE TABLE devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, last_ms INTEGER NOT NULL)')
            db.execute(f'PRAGMA application_id={APPLICATION_ID}')
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        elif (app_id, version) != (APPLICATION_ID, SCHEMA_VERSION):
            raise ValueError('该目录中的 SQLite 文件不属于 Power Monitor 日志')
        db.commit()
        if db.execute('PRAGMA journal_mode=WAL').fetchone()[0].lower() != 'wal':
            raise OSError('无法启用 SQLite WAL')
        db.execute('PRAGMA synchronous=FULL')
        return db
    except Exception:
        db.close()
        raise


class PowerLog:
    """Single SQLite writer. The sample worker only admits data to a bounded queue."""

    def __init__(self, directory, enabled, interval, simulation_root=None):
        self.simulation_root = simulation_root
        self.condition = threading.Condition()
        self.queue = deque()
        self.preferences = Path(validate_directory(directory, simulation_root)), enabled, interval
        self.generation = 0
        self.active = False
        self.error = None
        self.committed = 0
        self.dropped = 0
        self.inflight = 0
        self.last = {}
        self.stopping = False
        self.worker = None

    def configure(self, directory, enabled, interval):
        preferences = Path(directory), enabled, interval
        with self.condition:
            if self.preferences == preferences:
                return
            self.preferences = preferences
            self.generation += 1
            self.active = False
            self.error = None
            self.last.clear()
            self.condition.notify()

    def snapshot(self):
        with self.condition:
            directory, enabled, interval = self.preferences
            return dict(active=self.active, enabled=enabled, error=self.error, committed=self.committed,
                        pending=len(self.queue) + self.inflight, dropped=self.dropped,
                        interval_seconds=interval, directory=str(directory))

    def accept(self, device, ts_ms, monotonic_now, power, raw, unit):
        with self.condition:
            if not self.active or self.stopping:
                return
            key = device['id']
            interval = self.preferences[2]
            previous = self.last.get(key)
            if previous is not None and monotonic_now - previous < interval:
                return
            if len(self.queue) >= QUEUE_CAPACITY:
                self.active = False
                self.error = '日志写入积压，已暂停记录'
                self.dropped += 1
                return
            self.last[key] = monotonic_now
            self.queue.append((ts_ms, key, device['name'], power, raw, device['amplification'], unit,
                               self.session_id, interval * 1000))
            self.condition.notify()

    def start(self):
        self.worker = threading.Thread(target=self._run, name='Power SQLite writer', daemon=True)
        self.worker.start()

    def shutdown(self):
        with self.condition:
            self.stopping = True
            self.active = False
            self.condition.notify()
        if self.worker:
            self.worker.join(timeout=10)
            if self.worker.is_alive():
                raise RuntimeError('功率日志尚未写完')

    def _run(self):
        generation = -1
        db = None
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.queue or self.stopping or generation != self.generation)
                    if self.queue:
                        batch = [self.queue.popleft() for _ in range(min(len(self.queue), 256))]
                        self.inflight = len(batch)
                        changed = False
                    elif self.stopping:
                        return
                    else:
                        generation = self.generation
                        path, enabled, _ = self.preferences
                        changed = True
                if changed:
                    if db is not None:
                        db.close()
                        db = None
                    if not enabled:
                        continue
                    try:
                        validate_directory(str(path), self.simulation_root)
                        db = open_writer(path)
                    except (OSError, sqlite3.Error, ValueError) as error:
                        with self.condition:
                            if generation == self.generation:
                                self.error = f'日志无法打开，请检查目录权限与磁盘：{error}'
                        continue
                    with self.condition:
                        if generation == self.generation and not self.stopping:
                            self.session_id = uuid4().hex
                            self.active = True
                    continue

                try:
                    latest = {row[1]: (row[1], row[2], row[0]) for row in batch}
                    with db:
                        db.executemany(f'INSERT INTO samples ({FIELDS}, session_id, interval_ms) VALUES (?,?,?,?,?,?,?,?,?)', batch)
                        db.executemany('''INSERT INTO devices (id, name, last_ms) VALUES (?,?,?)
                            ON CONFLICT(id) DO UPDATE SET name=excluded.name, last_ms=excluded.last_ms''',
                                       latest.values())
                except (OSError, sqlite3.Error) as error:
                    with self.condition:
                        self.dropped += len(batch) + len(self.queue)
                        self.queue.clear()
                        self.inflight = 0
                        self.active = False
                        if generation == self.generation:
                            self.error = f'日志写入失败，已暂停记录：{error}'
                else:
                    with self.condition:
                        self.committed += len(batch)
                        self.inflight = 0
        finally:
            if db is not None:
                db.close()


@contextmanager
def open_history(directory):
    path = Path(directory) / DATABASE
    if not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        deadline = time.monotonic() + 12
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        if (db.execute('PRAGMA application_id').fetchone()[0], db.execute('PRAGMA user_version').fetchone()[0]) != (APPLICATION_ID, SCHEMA_VERSION):
            raise ValueError('所选目录的 SQLite 文件格式不兼容')
        with db:
            db.execute('BEGIN')
            yield db


def range_params(params):
    start = int(params['start'])
    end = int(params['end'])
    if not 0 <= start < end <= 253402271999999:
        raise ValueError('开始时间必须早于结束时间')
    if end - start > MAX_RANGE_MS:
        raise ValueError('单次查询最多 7 天，请缩短时间范围')
    return start, end


def device_ids(values):
    if not 1 <= len(values) <= 32 or len(set(values)) != len(values) or any(not DEVICE_ID.fullmatch(value) for value in values):
        raise ValueError('通道选择无效')
    return values


def catalog(directory):
    with open_history(directory) as db:
        rows = db.execute('SELECT id, name FROM devices ORDER BY last_ms DESC, id') if db else []
        return dict(devices=[dict(row) for row in rows])


def _range_rows(db, columns, channel, start, end):
    return db.execute(f'''SELECT {columns} FROM samples WHERE device_id=? AND ts_ms>=? AND ts_ms<?
        ORDER BY ts_ms, id''', (channel, start, end))


def history_series(directory, start, end, channels, buckets=240):
    results = {}
    shown = 0
    with open_history(directory) as db:
        for channel in channels:
            paths = []
            if db is None:
                results[channel] = paths
                continue
            path = []
            current_bucket = None
            previous = None
            first = low = high = last = None
            for seq, row in enumerate(_range_rows(db, 'ts_ms, power_w, session_id, interval_ms', channel, start, end)):
                stamp, watts, session, interval = row
                bucket = (stamp - start) * buckets // (end - start)
                gap = previous is not None and (
                    previous[0] != session or stamp - previous[1] > max(5000, 2 * interval + 1000)
                )
                if last is not None and (gap or bucket != current_bucket):
                    path.extend(point[1:] for point in sorted({first, low, high, last}))
                    first = low = high = last = None
                    if gap:
                        paths.append(path)
                        shown += len(path)
                        if shown > 40_000:
                            raise ValueError('这一时段的曲线片段过多，请缩短时间范围')
                        path = []
                point = (seq, stamp, watts)
                if first is None:
                    first = low = high = point
                if watts < low[2]:
                    low = point
                if watts > high[2]:
                    high = point
                last = point
                current_bucket = bucket
                previous = (session, stamp)
            if last is not None:
                path.extend(point[1:] for point in sorted({first, low, high, last}))
                paths.append(path)
                shown += len(path)
            if shown > 40_000:
                raise ValueError('这一时段的曲线点数过多，请缩短时间范围')
            results[channel] = paths
    return dict(series=results)


def history_table(directory, start, end, channel, page):
    if not 0 <= page <= 1_000_000:
        raise ValueError('页码无效')
    with open_history(directory) as db:
        if db is None:
            return dict(rows=[], total=0, page=0, page_size=PAGE_SIZE)
        params = channel, start, end
        total = db.execute('SELECT COUNT(*) FROM samples WHERE device_id=? AND ts_ms>=? AND ts_ms<?', params).fetchone()[0]
        page = min(page, max(0, (total - 1) // PAGE_SIZE))
        rows = db.execute(f'''SELECT {FIELDS} FROM samples WHERE device_id=? AND ts_ms>=? AND ts_ms<?
                             ORDER BY ts_ms, id LIMIT ? OFFSET ?''', (*params, PAGE_SIZE, page * PAGE_SIZE))
        return dict(rows=[dict(row) for row in rows], total=total, page=page, page_size=PAGE_SIZE)


def export_csv(directory, start, end, channel):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(('time_utc8', *FIELDS.split(', ')))
    with open_history(directory) as db:
        if db:
            for count, row in enumerate(_range_rows(db, FIELDS, channel, start, end), start=1):
                if count > MAX_EXPORT_ROWS:
                    raise ValueError('CSV 每次最多导出 100,000 条，请缩短时间范围')
                stamp = datetime.fromtimestamp(row['ts_ms'] / 1000, LOCAL_TIME).isoformat(timespec='milliseconds')
                values = list(row)
                if values[2].lstrip().startswith(('=', '+', '-', '@')):
                    values[2] = "'" + values[2]
                writer.writerow((stamp, *values))
    return output.getvalue().encode('utf-8-sig')
