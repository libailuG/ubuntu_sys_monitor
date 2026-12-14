#!/usr/bin/env python3
"""GTK floating frontend for SysFloat on GNOME/X11."""

import calendar
import json
from datetime import date, datetime
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402


BUS_NAME = "io.github.sysfloat.Monitor"
OBJECT_PATH = "/io/github/sysfloat/Monitor"
INTERFACE = "io.github.sysfloat.Monitor"

CSS = b"""
#sysfloat-window { background: transparent; }
#sysfloat-card {
    min-width: 270px;
    padding: 11px 15px 12px;
    background: linear-gradient(125deg, rgba(27,38,57,0.80), rgba(16,23,36,0.80));
    border: none;
    border-radius: 14px;
}
#sysfloat-card label {
    color: #f3f7ff;
    font: 14px Ubuntu, sans-serif;
    font-feature-settings: "tnum";
}
#sysfloat-card .percent { font-weight: bold; }
#sysfloat-card .meta, #sysfloat-card .details { color: #c6d3e5; }
#sysfloat-card .countdown-value, #sysfloat-card .payday-value {
    color: #65ead4;
    font-size: 16px;
    font-weight: bold;
}
#sysfloat-card .payday-value { color: #85bbff; }
#sysfloat-card .details { padding-top: 6px; font-size: 13px; }
separator { background: rgba(255,255,255,0.13); min-height: 1px; margin: 5px 0; }
#sysfloat-card progressbar.horizontal, #sysfloat-card progressbar.horizontal trough,
#sysfloat-card progressbar.horizontal progress {
    min-width: 1px;
    min-height: 6px;
    border: none;
    box-shadow: none;
    border-radius: 4px;
}
progressbar trough { background: rgba(148,163,184,0.22); }
progressbar progress { background-image: none; }
.cpu-bar progress { background-color: #5eead4; }
.gpu-bar progress { background-color: #b097ff; }
.ram-bar progress { background-color: #60a5fa; }
.vram-bar progress { background-color: #f472b6; }
"""


def format_rate(value):
    amount = float(value or 0)
    units = ("B/s", "KB/s", "MB/s", "GB/s")
    index = 0
    while amount >= 1024 and index < len(units) - 1:
        amount /= 1024
        index += 1
    digits = 0 if amount >= 100 or index == 0 else 1
    return f"{amount:.{digits}f} {units[index]}"


def format_gib(value):
    return f"{float(value or 0) / 1073741824:.1f} G"


def format_uptime(seconds):
    minutes = int(float(seconds or 0) / 60)
    days, remainder = divmod(minutes, 1440)
    hours, minutes = divmod(remainder, 60)
    return f"{days}天 {hours}小时" if days else f"{hours}小时 {minutes}分"


class SysFloatWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="SysFloat")
        self.expanded = False
        self.proxy = None
        self.drag_origin = None
        self.drag_moved = False
        self.position_path = Path.home() / ".config/sysfloat/window.json"
        self.window_config = self._load_window_config()
        self.work_end_hour, self.work_end_minute = self._load_work_end_time()
        self.payday_day = self._load_payday_day()
        if "x" in self.window_config and "y" in self.window_config:
            self.saved_position = (
                int(self.window_config["x"]),
                int(self.window_config["y"]),
            )
        else:
            self.saved_position = None
        self.click_through = bool(self.window_config.get("click_through", False))

        self.set_name("sysfloat-window")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(False)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.stick()

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)
        self.set_app_paintable(True)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.card = Gtk.EventBox()
        self.card.set_visible_window(False)
        self.card.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.surface = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=0, name="sysfloat-card"
        )
        self.card.add(self.surface)
        self.add(self.card)

        self.metrics = {}
        for name in ("CPU", "GPU", "RAM", "VRAM"):
            row = Gtk.Box(spacing=5, height_request=25)
            label = self._label(name)
            label.set_size_request(45, -1)
            percent = self._label("—", "percent", xalign=1)
            percent.set_size_request(39, -1)
            bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, margin_start=4, margin_end=4)
            bar.get_style_context().add_class(name.lower() + "-bar")
            meta = self._label("—", "meta", xalign=1)
            meta.set_size_request(58, -1)
            for widget in (label, percent, bar, meta):
                row.pack_start(widget, widget is bar, True, 0)
            self.surface.add(row)
            self.metrics[name] = (row, percent, bar, meta)

        self.surface.add(Gtk.Separator())
        self.rates = {}
        for pair in ((("↓", "download_bps"), ("↑", "upload_bps")),
                     (("读", "read_bps"), ("写", "write_bps"))):
            line = Gtk.Box(homogeneous=True, spacing=24, height_request=22)
            for symbol, key in pair:
                cell = Gtk.Box()
                cell.add(self._label(symbol, "meta"))
                self.rates[key] = self._label("—", xalign=1)
                cell.pack_end(self.rates[key], False, False, 0)
                line.add(cell)
            self.surface.add(line)

        self.surface.add(Gtk.Separator())
        countdown_box = Gtk.Box(spacing=8, height_request=21)
        self.countdown_label = self._label("周一 · 下班倒计时", "meta")
        countdown_box.pack_start(self.countdown_label, False, False, 0)
        self.countdown_value = self._label("--:--:--", "countdown-value", xalign=1)
        countdown_box.pack_end(self.countdown_value, False, False, 0)
        self.surface.pack_start(countdown_box, False, False, 0)

        payday_box = Gtk.Box(spacing=8, height_request=21)
        self.payday_label = self._label("发薪倒计时", "meta")
        payday_box.pack_start(self.payday_label, False, False, 0)
        self.payday_value = self._label("-- 天", "payday-value", xalign=1)
        payday_box.pack_end(self.payday_value, False, False, 0)
        self.surface.pack_start(payday_box, False, False, 0)

        self.details = self._label("等待采集服务…", "details")
        self.details.set_line_wrap(True)
        self.details.set_max_width_chars(32)
        self.surface.pack_start(self.details, False, False, 0)
        self.details.set_no_show_all(True)
        self.details.hide()

        self.card.connect("button-press-event", self._on_button_press)
        self.card.connect("motion-notify-event", self._on_motion)
        self.card.connect("button-release-event", self._on_button_release)
        self.connect("delete-event", lambda *_args: Gtk.main_quit())
        self.connect("screen-changed", lambda *_args: self._place_initial())
        self.connect("realize", lambda *_args: GLib.idle_add(self._apply_click_through))

        self.show_all()
        self.details.hide()
        self._update_countdown()
        GLib.timeout_add_seconds(1, self._update_countdown)
        GLib.idle_add(self._place_initial)
        self._connect_dbus()

    @staticmethod
    def _label(text, style="", xalign=0):
        label = Gtk.Label(label=text, xalign=xalign)
        if style:
            label.get_style_context().add_class(style)
        return label

    def _set_metric(self, name, value, text):
        row, percent, bar, meta = self.metrics[name]
        row.show()
        percent.set_text("—" if value is None else f"{value:.0f}%")
        bar.set_fraction(max(0, min(1, (value or 0) / 100)))
        meta.set_text(text)

    def _load_window_config(self):
        try:
            data = json.loads(self.position_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return {}

    def _load_work_end_time(self):
        path = Path.home() / ".config/sysfloat/config.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            value = str(data.get("work_end_time", "18:00"))
            hour_text, minute_text = value.split(":", 1)
            hour, minute = int(hour_text), int(minute_text)
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return hour, minute
        except (OSError, AttributeError, TypeError, ValueError, json.JSONDecodeError):
            pass
        return 18, 0

    def _load_payday_day(self):
        path = Path.home() / ".config/sysfloat/config.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            day = int(data.get("payday_day", 15))
            if 1 <= day <= 31:
                return day
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass
        return 15

    def _payday_for_month(self, year, month):
        last_day = calendar.monthrange(year, month)[1]
        return date(year, month, min(self.payday_day, last_day))

    def _update_countdown(self):
        now = datetime.now()
        weekdays = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
        self.countdown_label.set_text(f"{weekdays[now.weekday()]} · 下班倒计时")
        target = now.replace(
            hour=self.work_end_hour,
            minute=self.work_end_minute,
            second=0,
            microsecond=0,
        )
        remaining = int((target - now).total_seconds())
        if remaining <= 0:
            self.countdown_value.set_text("已下班")
        else:
            hours, remainder = divmod(remaining, 3600)
            minutes, seconds = divmod(remainder, 60)
            self.countdown_value.set_text(f"{hours:02d}:{minutes:02d}:{seconds:02d}")

        today = now.date()
        payday = self._payday_for_month(today.year, today.month)
        if today > payday:
            if today.month == 12:
                payday = self._payday_for_month(today.year + 1, 1)
            else:
                payday = self._payday_for_month(today.year, today.month + 1)
        days_left = (payday - today).days
        self.payday_value.set_text("今天发薪" if days_left == 0 else f"{days_left} 天")
        return GLib.SOURCE_CONTINUE

    def _save_position(self):
        x, y = self.get_position()
        try:
            self.position_path.parent.mkdir(parents=True, exist_ok=True)
            self.window_config.update({"x": x, "y": y})
            self.position_path.write_text(
                json.dumps(self.window_config, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            self.saved_position = (x, y)
        except OSError as error:
            print(f"Unable to save SysFloat position: {error}", flush=True)

    def _apply_click_through(self):
        # set_pass_through alone is compositor-dependent. On X11, an empty
        # input shape guarantees that pointer events target the window below.
        input_region = (
            cairo.Region()
            if self.click_through
            else cairo.Region(cairo.RectangleInt(0, 0, 32767, 32767))
        )
        for widget in (self, self.card):
            window = widget.get_window()
            if window is not None:
                window.set_pass_through(self.click_through)
                window.input_shape_combine_region(input_region, 0, 0)
        return GLib.SOURCE_REMOVE

    def _place_initial(self):
        if self.saved_position is not None:
            self.move(*self.saved_position)
            return GLib.SOURCE_REMOVE

        display = self.get_display()
        monitor = display.get_primary_monitor()
        if monitor is None:
            monitor = display.get_monitor(0)
        if monitor is None:
            return GLib.SOURCE_REMOVE
        workarea = monitor.get_workarea()
        width, _height = self.get_size()
        self.move(workarea.x + workarea.width - width - 18, workarea.y + 18)
        return GLib.SOURCE_REMOVE

    def _on_button_press(self, _widget, event):
        if event.button != 1:
            return False
        window_x, window_y = self.get_position()
        self.drag_origin = (event.x_root, event.y_root, window_x, window_y)
        self.drag_moved = False
        return True

    def _on_motion(self, _widget, event):
        if self.drag_origin is None or not (event.state & Gdk.ModifierType.BUTTON1_MASK):
            return False
        pointer_x, pointer_y, window_x, window_y = self.drag_origin
        delta_x = int(event.x_root - pointer_x)
        delta_y = int(event.y_root - pointer_y)
        if abs(delta_x) > 3 or abs(delta_y) > 3:
            self.drag_moved = True
        if self.drag_moved:
            self.move(window_x + delta_x, window_y + delta_y)
        return True

    def _on_button_release(self, _widget, event):
        if event.button != 1 or self.drag_origin is None:
            return False
        if self.drag_moved:
            self._save_position()
        else:
            self.expanded = not self.expanded
            self.details.set_visible(self.expanded)
        self.drag_origin = None
        self.drag_moved = False
        return True

    def _connect_dbus(self):
        try:
            self.proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.NONE,
                None,
                BUS_NAME,
                OBJECT_PATH,
                INTERFACE,
                None,
            )
            self.proxy.connect("g-signal", self._on_signal)
            result = self.proxy.call_sync(
                "GetSnapshot", None, Gio.DBusCallFlags.NONE, 2000, None
            )
            self._update(result.unpack()[0])
        except GLib.Error as error:
            print(f"SysFloat D-Bus unavailable: {error.message}", flush=True)
            self.proxy = None
            GLib.timeout_add_seconds(2, self._retry_dbus)

    def _retry_dbus(self):
        if self.proxy is None:
            self._connect_dbus()
        return GLib.SOURCE_REMOVE

    def _on_signal(self, _proxy, _sender, signal_name, parameters):
        if signal_name == "Snapshot":
            self._update(parameters.unpack()[0])

    def _update(self, payload):
        try:
            data = json.loads(payload)
        except (TypeError, json.JSONDecodeError):
            return

        cpu = data.get("cpu", {})
        memory = data.get("memory", {})
        gpu = data.get("gpu")
        network = data.get("network", {})
        disk_io = data.get("disk_io", {})
        root = data.get("root_disk", {})
        def temperature(device):
            value = device.get("temperature")
            return "—" if value is None else f"{value:.0f}°C"

        self._set_metric("CPU", cpu.get("percent"), temperature(cpu))
        self._set_metric("RAM", memory.get("percent"), format_gib(memory.get("used_bytes")))
        for source in (network, disk_io):
            for key, value in source.items():
                if key in self.rates:
                    self.rates[key].set_text(format_rate(value))

        details = [
            f"负载 {cpu.get('load1', 0):.2f}   ·   内存总量 {format_gib(memory.get('total_bytes'))}",
            f"根分区 {root.get('percent', 0):.0f}%   ·   Swap {memory.get('swap_percent', 0):.0f}%",
            f"已运行 {format_uptime(data.get('uptime_seconds'))}",
        ]
        if gpu:
            self._set_metric("GPU", gpu.get("percent"), temperature(gpu))
            used = gpu.get("memory_used_bytes")
            total = gpu.get("memory_total_bytes")
            fraction = 100 * used / total if total and used is not None else None
            self._set_metric("VRAM", fraction, format_gib(used) if used is not None else "—")
            details.append(gpu.get("name", "GPU").replace("NVIDIA GeForce ", ""))
            power = gpu.get("power_watts")
            watts = "—" if power is None else f"{power:.1f} W"
            capacity = format_gib(total) if total else "—"
            details.append(f"显存总量 {capacity}   ·   功耗 {watts}")
        else:
            for name in ("GPU", "VRAM"):
                self.metrics[name][0].hide()
        self.details.set_text("\n".join(details))


if __name__ == "__main__":
    SysFloatWindow()
    Gtk.main()
