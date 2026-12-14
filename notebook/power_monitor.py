"""Read Qchip Power Monitor from the same computer. Python standard library only.

    from power_monitor import connect
    monitor = connect()
    print(monitor.devices())
    output0 = monitor["output"]
    watts = output0.readPowerMeter()        # fresh, before GUI gain
    sample = output0.read_sample()          # both raw_w and power_w, one acquisition

Only the app owns VISA. No script request changes the GUI, hardware or sampling schedule.
"""
import http.client
import json
import math
import socket
import time
from urllib.parse import urlencode

__all__ = ["connect", "MonitorError", "PowerMonitor", "PowerMeter"]


class MonitorError(RuntimeError):
    """The app or a selected device is unavailable. No substitute sample was used."""


def _timeout(value):
    if type(value) not in (int, float) or not 0.01 <= value <= 12:
        raise ValueError("timeout 应在 0.01 到 12 秒之间")
    return float(value)


def _field(value):
    if value not in ("raw_w", "power_w"):
        raise ValueError("field 只能是 'raw_w' 或 'power_w'")
    return value


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _usable(sample):
    return (_number(sample.get("raw_w")) and abs(sample["raw_w"]) <= 1e20
            and _number(sample.get("power_w")) and _number(sample.get("last_read_at")))


def connect(*, simulation=False, timeout=3.0, field="raw_w"):
    """Connect to the local app. timeout is per reading, in seconds. No hardware fallback."""
    return PowerMonitor(simulation, timeout, field)


class PowerMonitor:
    def __init__(self, simulation=False, timeout=3.0, field="raw_w"):
        if type(simulation) is not bool:
            raise ValueError("simulation 必须为 True 或 False")
        self.simulation = simulation
        self.port = 28875 if simulation else 8875
        self.timeout = _timeout(timeout)
        self.field = _field(field)
        caps = self._get("/api/capabilities", self.timeout)
        if caps.get("protocol") != "qchip.power.local.v1" or caps.get("simulation") is not simulation:
            raise MonitorError(f"端口 {self.port} 的服务类型或模拟模式不匹配")
        if caps.get("ready") is not True:
            raise MonitorError("Power Monitor 尚未就绪，请等窗口打开后重试")
        self.version = caps.get("version")
        self.fresh_sample = caps.get("fresh_sample") is True
        if not self.fresh_sample and self.version != "0.2.0":
            raise MonitorError("此版本不支持新样本读取，请升级 Power Monitor")

    def _get(self, path, timeout):
        # No proxy, redirects, session token, POSTs or access to remote hosts.
        if timeout <= 0:
            raise TimeoutError("等待读数超时")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            payload = json.loads(response.read(1024 * 1024))
        except (TimeoutError, socket.timeout):
            raise TimeoutError("等待 Power Monitor 响应超时") from None
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise MonitorError(f"本机 Power Monitor 无法访问或响应无效（端口 {self.port}），请检查程序是否运行") from exc
        finally:
            connection.close()
        if not isinstance(payload, dict):
            raise MonitorError("Power Monitor 返回了未知格式的数据")
        if response.status == 408:
            raise TimeoutError("等待新的有效功率读数超时")
        if response.status != 200:
            raise MonitorError(payload.get("error") or f"Power Monitor HTTP {response.status}")
        return payload

    def _state(self, timeout):
        state = self._get("/api/power/v1/state", timeout)
        if (state.get("schema") != "qchip.power.state.v1" or state.get("simulation") is not self.simulation
                or state.get("version") != self.version):
            raise MonitorError("Power Monitor 服务或版本已变化，请重新 connect()")
        return state

    def devices(self):
        """List all devices without querying instruments or returning saved USB addresses."""
        state = self._state(self.timeout)
        by_id = {d["id"]: d for d in state["devices"]}
        order = state["visible_ids"] + [key for key in by_id if key not in state["visible_ids"]]
        return [dict(name=d["name"], id=d["id"], connected=d["connected"] and d["status"] == "connected",
                     visible=d["id"] in state["visible_ids"], amplification=d["amplification"],
                     observed_hz=d["observed_hz"]) for d in map(by_id.__getitem__, order)]

    def meter(self, name, *, field=None, address=None):
        """Resolve a unique display name once. Optionally cross-check a known USB address."""
        state = self._state(self.timeout)
        matches = [d for d in state["devices"] if d["name"] == name]
        if not matches:
            raise MonitorError(f"找不到功率计 {name!r}，请用 monitor.devices() 查看名称")
        if len(matches) != 1:
            raise MonitorError(f"功率计 {name!r} 重名，请在设置中指定唯一名称")
        device = matches[0]
        if address is not None and device["address"] != address:
            raise MonitorError(f"功率计 {name!r} 的 USB 地址与预期不符")
        return PowerMeter(self, state, device, self.field if field is None else _field(field))

    __getitem__ = meter


class PowerMeter:
    """A specific app-owned meter, bound by ID and sampling session."""
    def __init__(self, monitor, state, device, field):
        self.monitor = monitor
        self.name = device["name"]
        self.id = device["id"]
        self.field = field
        self._address = device["address"]
        self._stream = device.get("stream_id")
        self._gain = device["amplification"]
        self._count = device["valid_count"]
        self._check(state)

    def _check(self, state):
        device = next((d for d in state["devices"] if d["id"] == self.id), None)
        if device is None or device["address"] != self._address:
            raise MonitorError(f"{self.name} 已移除或更换，请检查设备")
        if self.id not in state["visible_ids"]:
            raise MonitorError(f"{self.name} 已隐藏，请在总览中显示这台设备")
        if not device["connected"] or device["status"] != "connected" or not device["connect"]:
            raise MonitorError(f"{self.name} 未连接，请检查 Power Monitor")
        if self.monitor.fresh_sample and (not self._stream or device.get("stream_id") != self._stream):
            raise MonitorError(f"{self.name} 采样已中断，请重新获取功率计对象")
        if not self.monitor.fresh_sample and device["valid_count"] < self._count:
            raise MonitorError(f"{self.name} 采样计数回退，请重新 connect()")
        if self.field == "power_w" and device["amplification"] != self._gain:
            raise MonitorError(f"{self.name} 补偿值已改变，请核对后重新获取功率计对象")
        return device

    def _legacy(self, deadline):
        # 0.2.0 can have exactly one transaction in flight at the first snapshot.
        # Ignore it even when valid. A failed transaction never advances valid_count.
        before = self._check(self.monitor._state(deadline - time.monotonic()))
        count = before["valid_count"]
        previous = before["last_read_at"]
        last = count
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("等待新的有效功率读数超时")
            time.sleep(min(0.025, remaining))
            d = self._check(self.monitor._state(deadline - time.monotonic()))
            if d["valid_count"] < last:
                raise MonitorError("采样计数回退，请重新 connect()")
            advanced = d["valid_count"] > last
            last = d["valid_count"]
            self._count = last
            if (advanced and last >= count + 2 and not d["reading_error"] and _usable(d)
                    and (previous is None or d["last_read_at"] > previous)):
                # v0.2.0 has no reliable start time for a particular valid reading.
                return {k: d[k] for k in ("name", "id", "raw_w", "power_w", "amplification",
                                         "source_unit", "last_read_at", "valid_count")}
            if _number(d["last_read_at"]) and (previous is None or d["last_read_at"] > previous):
                previous = d["last_read_at"]

    def read_sample(self, *, timeout=None):
        """Return a fresh sample with both W fields and Unix completion time (seconds)."""
        seconds = self.monitor.timeout if timeout is None else _timeout(timeout)
        deadline = time.monotonic() + seconds
        try:
            if self.monitor.fresh_sample:
                query = urlencode(dict(id=self.id, stream_id=self._stream, timeout_ms=int(seconds * 1000)))
                sample = self.monitor._get("/api/power/v1/sample?" + query, seconds)
                if (sample.get("simulation") is not self.monitor.simulation or sample.get("id") != self.id
                        or sample.get("stream_id") != self._stream or not _usable(sample)
                        or type(sample.get("baseline_read_count")) is not int
                        or type(sample.get("read_id")) is not int or sample["read_id"] <= sample["baseline_read_count"]
                        or not _number(sample.get("read_started_at"))):
                    raise MonitorError("新样本无效或与所选设备不匹配")
                if self.field == "power_w" and sample.get("amplification") != self._gain:
                    raise MonitorError("补偿值已改变，请核对后重新获取功率计对象")
            else:
                sample = self._legacy(deadline)
            if time.monotonic() > deadline:
                raise TimeoutError()
            return sample
        except TimeoutError:
            raise TimeoutError(f"{self.name} 在 {seconds:g} s 内未收到新有效读数，请检查采样速度和量程") from None
        except MonitorError as error:
            raise MonitorError(f"{self.name} ({self.id}) 读取失败，{error}") from error

    def readPowerMeter(self, *, timeout=None):
        """Fresh W, raw unless field='power_w' was requested."""
        return self.read_sample(timeout=timeout)[self.field]

    readPowerWatt = readPowerMeter

    def readPowerDBM(self, *, timeout=None):
        """Convert a fresh reading locally. Nonpositive watts have no finite dBm."""
        watts = self.readPowerMeter(timeout=timeout)
        return 10 * (math.log10(watts) + 3) if watts > 0 else math.nan

    def setUnit(self, unit):
        """Qchip Driver preflight only. Never send a setting to hardware or GUI."""
        if unit != "W":
            raise ValueError("接口固定返回 W，请用 readPowerDBM() 在本地换算 dBm")
        d = self._check(self.monitor._state(self.monitor.timeout))
        if not _usable(d) or d["reading_error"]:
            self.readPowerMeter()

    def getUnit(self):
        return "W"
