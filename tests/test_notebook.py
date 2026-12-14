"""Loopback fixtures only. Exercise the exact stand-alone module shipped to Jupyter."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import io
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
from urllib.request import build_opener, ProxyHandler, Request
import zipfile

from model import FakeDriver, Monitor, watts_from_reading
from service import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notebook"))
from power_monitor import connect, MonitorError, PowerMonitor


class ClientTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        self.model = m = Monitor(folder, True)
        self.first = m.config["devices"][0]
        self.first.update(name="output", amplification=20)
        self.key = self.first["id"]
        m.config["visible_ids"] = [self.key]
        self.server = s = make_server(0, folder, True, m)
        s.ready.set()
        self.base = f"http://127.0.0.1:{s.server_port}"
        self.op = build_opener(ProxyHandler({}))
        stack.callback(s.server_close)
        stack.callback(m.shutdown)
        thread = threading.Thread(target=s.serve_forever, kwargs=dict(poll_interval=0.02), daemon=True)
        thread.start()
        stack.callback(thread.join, 2)
        stack.callback(s.shutdown)
        # Pin all requests to this isolated, ephemeral simulation.
        get = PowerMonitor._get
        def local(client, path, timeout):
            client.port = s.server_port
            return get(client, path, timeout)
        stack.enter_context(patch.object(PowerMonitor, "_get", local))
        self.pm = connect(simulation=True)
        self.readings = queue.Queue()
        self.started = queue.Queue()
        readings, started = self.readings, self.started

        class Controlled(FakeDriver):
            def read(self):
                started.put(self.address)
                item = readings.get(timeout=3)
                if isinstance(item, Exception):
                    raise item
                value, unit = item
                return watts_from_reading(value, unit), unit
        m.driver_factory = Controlled
        m.start()
        self.assertEqual(self.started.get(timeout=2), self.first["address"])
        self.pool = stack.enter_context(ThreadPoolExecutor(max_workers=4))
        stack.callback(self.readings.put, OSError("end fixture"))

    def intent(self, action, **params):
        self.model.intent(dict(id=str(time.time_ns()), action=action, params=params))

    def waiting(self, *calls):
        # Wait for actual admission into Condition.wait, without guessing HTTP timing.
        wait = self.model.sample_ready.wait
        blocked = threading.Event()
        seen = set()
        def signal(timeout):
            seen.add(threading.get_ident())
            if len(seen) == len(calls):
                blocked.set()
            return wait(timeout)
        with patch.object(self.model.sample_ready, "wait", signal):
            futures = [self.pool.submit(call) for call in calls]
            self.assertTrue(blocked.wait(2))
            return futures

    def test_preexisting_and_inflight_and_overrange_are_skipped(self):
        self.readings.put((0.1, "W"))
        self.started.get(timeout=1)
        raw = self.pm["output"]
        scaled = self.pm.meter("output", field="power_w")
        raw.setUnit("W")
        self.assertEqual(raw.getUnit(), "W")
        with self.assertRaises(ValueError):
            raw.setUnit("DBM")
        futures = self.waiting(raw.read_sample, raw.readPowerMeter, scaled.readPowerWatt, raw.readPowerDBM)
        self.readings.put((0.2, "W"))  # transaction already active at admission
        self.readings.put((9.9e37, "W"))
        self.readings.put((-30, "DBM"))
        sample, w, corrected, dbm = [future.result(2) for future in futures]
        self.assertEqual((sample["baseline_read_count"], sample["read_id"], sample["valid_count"]), (2, 4, 3))
        self.assertEqual(sample["source_unit"], "DBM")
        self.assertLessEqual(sample["read_started_at"], sample["last_read_at"])
        self.assertAlmostEqual(w, 1e-6)
        self.assertAlmostEqual(corrected, 100*w)
        self.assertAlmostEqual(dbm, -30)
        self.assertEqual(self.model.config["settings"]["unit"], "dBm")
        self.assertEqual(self.model.states[self.key]["invalid_count"], 1)

    def test_same_identity_after_rename_and_gain_guard(self):
        old = self.pm.meter("output", field="power_w")
        raw = self.pm["output"]
        self.intent("edit_device", device_id=self.key, name="renamed", amplification=10)
        future1, future2 = self.waiting(raw.readPowerMeter, old.readPowerMeter)
        self.readings.put((1, "W"))
        self.readings.put((-2e-10, "W"))
        self.assertEqual(future1.result(2), -2e-10)
        with self.assertRaisesRegex(MonitorError, "补偿"):
            future2.result(2)
        self.assertEqual(self.pm["renamed"].id, self.key)

    def test_timeout_does_not_trigger_reads_and_disconnect_is_fatal(self):
        meter = self.pm["output"]
        with self.assertRaisesRegex(TimeoutError, "output"):
            meter.readPowerMeter(timeout=0.12)
        self.assertEqual(self.model.states[self.key]["read_count"], 1)
        future, = self.waiting(meter.readPowerMeter)
        self.readings.put(OSError("fixture disconnected"))
        with self.assertRaisesRegex(MonitorError, "中断"):
            future.result(1)
        with self.assertRaisesRegex(MonitorError, "未连接"):
            self.pm["output"]

    def test_identity_visibility_and_stream_boundaries(self):
        meter = self.pm["output"]
        with self.assertRaises(MonitorError):
            self.pm.meter("output", address="not-this-sensor")
        with self.assertRaisesRegex(MonitorError, "找不到"):
            self.pm["missing"]
        second = self.model.config["devices"][1]
        self.intent("edit_device", device_id=second["id"], name="output", amplification=0)
        with self.assertRaisesRegex(MonitorError, "重名"):
            self.pm["output"]
        future, = self.waiting(meter.readPowerMeter)
        self.intent("selection", visible_ids=[])
        with self.assertRaisesRegex(MonitorError, "隐藏"):
            future.result(1)
        self.intent("selection", visible_ids=[self.key])
        with self.assertRaisesRegex(MonitorError, "中断"):
            meter.readPowerMeter()
        with self.assertRaisesRegex(MonitorError, "中断"):
            meter.setUnit("W")

    def test_only_local_ready_service_and_strict_queries(self):
        with self.assertRaises(MonitorError):
            connect()
        self.server.ready.clear()
        with self.assertRaises(MonitorError):
            connect(simulation=True)
        self.server.ready.set()
        path = self.base + "/api/power/v1/sample"
        stream = self.model.states[self.key]["stream_id"]
        query = f"?id={self.key}&stream_id={stream}&timeout_ms=5"
        for suffix, code in [("", 400),(query, 408),(query+"0"*5, 400),(query+"&id=x",400)]:
            with self.assertRaises(urllib.error.HTTPError) as problem:
                self.op.open(path + suffix, timeout=1)
            self.assertEqual(problem.exception.code, code)
        with self.assertRaises(urllib.error.HTTPError) as problem:
            self.op.open(Request(path+query,headers={"Origin":"https://example.invalid"}), timeout=1)
        self.assertEqual(problem.exception.code, 403)

    def test_legacy_needs_two_valid_samples_and_detects_restart(self):
        meter = self.pm["output"]
        self.pm.fresh_sample = False
        def state(count, timestamp, reading, error=None):
            snap = self.model.snapshot()
            snap["devices"][0].update(valid_count=count, last_read_at=timestamp, raw_w=reading,
                                      power_w=reading, reading_error=error)
            return snap
        snapshots = [state(20, 10, .1), state(21, 11, .2), state(21, 11, .2, "overrange"),
                     state(22, 11, .3), state(23, 12, None), state(24, 13, 0.)]
        with patch.object(self.pm, "_state", side_effect=snapshots):
            self.assertEqual(meter.readPowerMeter(), 0.)
        with patch.object(self.pm, "_state", side_effect=[state(30, 16, .3),state(28, 17, .4)]):
            with self.assertRaisesRegex(MonitorError, "回退"):
                meter.readPowerMeter()

    def test_kit_is_generic_and_has_no_outputs(self):
        with self.op.open(self.base + "/api/power/v1/jupyter.zip", timeout=2) as response:
            archive = io.BytesIO(response.read())
        with zipfile.ZipFile(archive) as kit:
            self.assertEqual(set(kit.namelist()), {"power_monitor.py", "PowerMonitor.ipynb", "LICENSE"})
            notebook = json.loads(kit.read("PowerMonitor.ipynb"))
            for cell in notebook["cells"]:
                self.assertFalse(cell.get("outputs"))
                if cell["cell_type"] == "code":
                    source = "".join(cell["source"])
                    self.assertNotIn("USB0", source)
                    compile(source, "<cell>", "exec")
