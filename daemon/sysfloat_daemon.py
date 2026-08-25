#!/usr/bin/env python3
"""SysFloat metrics collector and user-session D-Bus service."""

import csv
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402


BUS_NAME = "io.github.sysfloat.Monitor"
OBJECT_PATH = "/io/github/sysfloat/Monitor"
INTERFACE = "io.github.sysfloat.Monitor"

INTROSPECTION_XML = f"""
<node>
  <interface name='{INTERFACE}'>
    <method name='GetSnapshot'>
      <arg type='s' name='snapshot' direction='out'/>
    </method>
    <signal name='Snapshot'>
      <arg type='s' name='snapshot'/>
    </signal>
  </interface>
</node>
"""


def read_text(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return default


class MetricsCollector:
    def __init__(self):
        self.previous_time = time.monotonic()
        self.previous_cpu = self._cpu_totals()
        self.previous_network = self._network_totals()
        self.previous_disk = self._disk_totals()

    @staticmethod
    def _cpu_totals():
        fields = read_text("/proc/stat").splitlines()
        if not fields or not fields[0].startswith("cpu "):
            return 0, 0
        values = [int(value) for value in fields[0].split()[1:]]
        idle = sum(values[3:5])
        return sum(values), idle

    @staticmethod
    def _memory():
        values = {}
        for line in read_text("/proc/meminfo").splitlines():
            key, _, rest = line.partition(":")
            match = re.search(r"\d+", rest)
            if match:
                values[key] = int(match.group()) * 1024

        total = values.get("MemTotal", 0)
        available = values.get("MemAvailable", 0)
        used = max(0, total - available)
        swap_total = values.get("SwapTotal", 0)
        swap_used = max(0, swap_total - values.get("SwapFree", 0))
        return {
            "total_bytes": total,
            "used_bytes": used,
            "percent": used * 100 / total if total else 0,
            "swap_total_bytes": swap_total,
            "swap_used_bytes": swap_used,
            "swap_percent": swap_used * 100 / swap_total if swap_total else 0,
        }

    @staticmethod
    def _network_totals():
        received = transmitted = 0
        for line in read_text("/proc/net/dev").splitlines()[2:]:
            if ":" not in line:
                continue
            interface, data = line.split(":", 1)
            if interface.strip() == "lo":
                continue
            fields = data.split()
            if len(fields) >= 9:
                received += int(fields[0])
                transmitted += int(fields[8])
        return received, transmitted

    @staticmethod
    def _disk_totals():
        read_sectors = write_sectors = 0
        for line in read_text("/proc/diskstats").splitlines():
            fields = line.split()
            if len(fields) < 14:
                continue
            name = fields[2]
            sys_path = Path("/sys/class/block") / name
            if not sys_path.exists() or (sys_path / "partition").exists():
                continue
            if name.startswith(("loop", "ram", "zram", "fd", "sr")):
                continue
            read_sectors += int(fields[5])
            write_sectors += int(fields[9])
        return read_sectors * 512, write_sectors * 512

    @staticmethod
    def _temperature():
        candidates = []
        paths = list(Path("/sys/class/thermal").glob("thermal_zone*/temp"))
        paths += list(Path("/sys/class/hwmon").glob("hwmon*/temp*_input"))
        for path in paths:
            try:
                value = float(path.read_text(encoding="utf-8").strip())
                celsius = value / 1000 if value > 250 else value
                if 0 < celsius < 150:
                    candidates.append(celsius)
            except (OSError, UnicodeError, ValueError):
                continue
        return max(candidates) if candidates else None

    @staticmethod
    def _gpu():
        """Return NVIDIA GPU metrics when the driver CLI is available."""
        executable = shutil.which("nvidia-smi")
        if executable is None:
            return None
        command = [
            executable,
            "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,"
            "temperature.gpu,power.draw",
            "--format=csv,noheader,nounits",
        ]
        try:
            result = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None

        def number(value):
            value = value.strip()
            if not value or value.lower() in {"n/a", "[n/a]"}:
                return None
            try:
                return float(value)
            except ValueError:
                return None

        gpus = []
        for fields in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
            if len(fields) != 7:
                continue
            used_mib = number(fields[3])
            total_mib = number(fields[4])
            gpus.append(
                {
                    "index": int(number(fields[0]) or 0),
                    "name": fields[1].strip(),
                    "percent": number(fields[2]),
                    "memory_used_bytes": used_mib * 1048576 if used_mib is not None else None,
                    "memory_total_bytes": total_mib * 1048576 if total_mib is not None else None,
                    "temperature": number(fields[5]),
                    "power_watts": number(fields[6]),
                }
            )
        return gpus[0] if gpus else None

    @staticmethod
    def _root_disk():
        try:
            usage = os.statvfs("/")
            total = usage.f_blocks * usage.f_frsize
            available = usage.f_bavail * usage.f_frsize
            used = max(0, total - available)
            return {
                "total_bytes": total,
                "used_bytes": used,
                "percent": used * 100 / total if total else 0,
            }
        except OSError:
            return {"total_bytes": 0, "used_bytes": 0, "percent": 0}

    @staticmethod
    def _uptime():
        try:
            return float(read_text("/proc/uptime").split()[0])
        except (ValueError, IndexError):
            return 0

    def collect(self):
        now = time.monotonic()
        elapsed = max(now - self.previous_time, 0.001)

        cpu_total, cpu_idle = self._cpu_totals()
        old_total, old_idle = self.previous_cpu
        total_delta = cpu_total - old_total
        idle_delta = cpu_idle - old_idle
        cpu_percent = (
            max(0, min(100, (total_delta - idle_delta) * 100 / total_delta))
            if total_delta > 0
            else 0
        )

        network = self._network_totals()
        disk = self._disk_totals()
        try:
            load1, load5, load15 = os.getloadavg()
        except OSError:
            load1 = load5 = load15 = 0

        snapshot = {
            "timestamp": int(time.time()),
            "cpu": {
                "percent": round(cpu_percent, 1),
                "temperature": self._temperature(),
                "load1": round(load1, 2),
                "load5": round(load5, 2),
                "load15": round(load15, 2),
            },
            "memory": self._memory(),
            "gpu": self._gpu(),
            "network": {
                "download_bps": max(0, (network[0] - self.previous_network[0]) / elapsed),
                "upload_bps": max(0, (network[1] - self.previous_network[1]) / elapsed),
            },
            "disk_io": {
                "read_bps": max(0, (disk[0] - self.previous_disk[0]) / elapsed),
                "write_bps": max(0, (disk[1] - self.previous_disk[1]) / elapsed),
            },
            "root_disk": self._root_disk(),
            "uptime_seconds": self._uptime(),
        }
        if snapshot["cpu"]["temperature"] is not None:
            snapshot["cpu"]["temperature"] = round(snapshot["cpu"]["temperature"], 1)

        self.previous_time = now
        self.previous_cpu = (cpu_total, cpu_idle)
        self.previous_network = network
        self.previous_disk = disk
        return snapshot


class MonitorService:
    def __init__(self):
        self.collector = MetricsCollector()
        self.connection = None
        self.registration_id = None
        self.snapshot = json.dumps(self.collector.collect(), separators=(",", ":"))
        self.node_info = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML)
        self.config = self._load_config()

    @staticmethod
    def _load_config():
        path = Path.home() / ".config/sysfloat/config.json"
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            config = {}
        interval = config.get("refresh_interval", 1.0)
        try:
            interval = max(0.25, min(10.0, float(interval)))
        except (TypeError, ValueError):
            interval = 1.0
        config["refresh_interval"] = interval
        return config

    def on_bus_acquired(self, connection, _name):
        self.connection = connection
        interface_info = self.node_info.interfaces[0]
        self.registration_id = connection.register_object(
            OBJECT_PATH, interface_info, self.on_method_call, None, None
        )

    def on_method_call(
        self,
        _connection,
        _sender,
        _object_path,
        _interface_name,
        method_name,
        _parameters,
        invocation,
    ):
        if method_name == "GetSnapshot":
            invocation.return_value(GLib.Variant("(s)", (self.snapshot,)))

    def update(self):
        self.snapshot = json.dumps(self.collector.collect(), separators=(",", ":"))
        if self.connection and self.registration_id:
            self.connection.emit_signal(
                None,
                OBJECT_PATH,
                INTERFACE,
                "Snapshot",
                GLib.Variant("(s)", (self.snapshot,)),
            )
        return GLib.SOURCE_CONTINUE

    def run(self):
        Gio.bus_own_name(
            Gio.BusType.SESSION,
            BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            self.on_bus_acquired,
            None,
            None,
        )
        interval_ms = int(self.config["refresh_interval"] * 1000)
        GLib.timeout_add(interval_ms, self.update)
        GLib.MainLoop().run()


if __name__ == "__main__":
    MonitorService().run()
