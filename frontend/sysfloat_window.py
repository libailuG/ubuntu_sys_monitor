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
window, #sysfloat-window {
    background-color: transparent;
}
#sysfloat-card {
    min-width: 340px;
    padding: 18px;
    color: #f8fafc;
    background-color: rgba(12, 18, 30, 0.80);
    border: none;
    border-radius: 18px;
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.52);
}
#sysfloat-card:hover {
    background-color: rgba(15, 23, 38, 0.88);
}
.metric-card {
    padding: 12px;
    background-color: rgba(30, 41, 59, 0.42);
    border: 1px solid rgba(148, 163, 184, 0.10);
    border-radius: 12px;
}
.metric-label {
    color: #94a3b8;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
}
.metric-value {
    color: #f8fafc;
    font-family: monospace;
    font-size: 28px;
    font-weight: bold;
}
.metric-meta {
    color: #94a3b8;
    font-family: monospace;
    font-size: 12px;
}
.section-label {
    color: #64748b;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
}
.section-value {
    color: #e2e8f0;
    font-family: monospace;
    font-size: 14px;
}
.vram-label {
    color: #94a3b8;
    font-family: monospace;
    font-size: 10px;
    font-weight: bold;
}
.accent-down { color: #5eead4; }
.accent-up { color: #a78bfa; }
.footer {
    color: #64748b;
    font-family: monospace;
    font-size: 11px;
}
.countdown-label {
    color: #94a3b8;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
}
.countdown-value {
    color: #5eead4;
    font-family: monospace;
    font-size: 17px;
    font-weight: bold;
}
.payday-value {
    color: #60a5fa;
    font-family: monospace;
    font-size: 15px;
    font-weight: bold;
}
.details {
    color: #94a3b8;
    font-family: monospace;
    font-size: 11px;
    padding-top: 2px;
}
separator {
    background-color: rgba(148, 163, 184, 0.12);
    min-height: 1px;
}
progressbar trough {
    min-height: 6px;
    border: none;
    border-radius: 4px;
    background-color: rgba(148, 163, 184, 0.14);
}
progressbar progress {
    min-height: 6px;
    border: none;
    border-radius: 4px;
}
.cpu-bar progress { background-color: #5eead4; }
.gpu-bar progress { background-color: #a78bfa; }
.vram-bar progress { background-color: #f472b6; }
.memory-bar progress { background-color: #60a5fa; }
tooltip {
    color: #f8fafc;
    background-color: #0f172a;
    border-radius: 8px;
}
"""


def format_rate(value):
    amount = float(value or 0)
    units = ("B/s", "K/s", "M/s", "G/s")
    index = 0
    while amount >= 1024 and index < len(units) - 1:
        amount /= 1024
        index += 1
    digits = 0 if amount >= 100 or index == 0 else 1
    return f"{amount:.{digits}f}{units[index]}"


def format_gib(value):
    return f"{float(value or 0) / 1073741824:.1f}G"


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
            orientation=Gtk.Orientation.VERTICAL, spacing=11, name="sysfloat-card"
        )
        self.card.add(self.surface)
        self.add(self.card)

        metrics = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True)
        cpu_panel, self.cpu_value, self.cpu_meta, self.cpu_bar = self._metric_panel(
            "CPU", "cpu-bar"
        )
        self.gpu_panel, self.gpu_value, self.gpu_meta, self.gpu_bar = self._metric_panel(
            "GPU", "gpu-bar"
        )
        vram_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        vram_header.pack_start(self._label("", "VRAM", "vram-label"), False, False, 0)
        self.gpu_vram_value = self._label("", "—", "vram-label", xalign=1)
        vram_header.pack_end(self.gpu_vram_value, False, False, 0)
        self.gpu_vram_bar = Gtk.ProgressBar()
        self.gpu_vram_bar.get_style_context().add_class("vram-bar")
        self.gpu_panel.pack_start(vram_header, False, False, 2)
        self.gpu_panel.pack_start(self.gpu_vram_bar, False, False, 0)
        metrics.pack_start(cpu_panel, True, True, 0)
        metrics.pack_start(self.gpu_panel, True, True, 0)
        self.surface.pack_start(metrics, False, False, 0)

        memory_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        memory_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        memory_header.pack_start(self._label("", "MEMORY", "section-label"), False, False, 0)
        self.memory_value = self._label("", "—", "section-value", xalign=1)
        memory_header.pack_end(self.memory_value, False, False, 0)
        self.memory_bar = Gtk.ProgressBar()
        self.memory_bar.get_style_context().add_class("memory-bar")
        memory_box.pack_start(memory_header, False, False, 0)
        memory_box.pack_start(self.memory_bar, False, False, 0)
        self.surface.pack_start(memory_box, False, False, 0)

        self.surface.pack_start(Gtk.Separator(), False, False, 0)
        io_grid = Gtk.Grid(column_spacing=22, row_spacing=4, column_homogeneous=True)
        io_grid.attach(self._label("", "NETWORK", "section-label"), 0, 0, 1, 1)
        io_grid.attach(self._label("", "DISK I/O", "section-label"), 1, 0, 1, 1)
        self.network_down = self._label("", "↓ —", "section-value accent-down")
        self.network_up = self._label("", "↑ —", "section-value accent-up")
        self.disk_read = self._label("", "R —", "section-value")
        self.disk_write = self._label("", "W —", "section-value")
        io_grid.attach(self.network_down, 0, 1, 1, 1)
        io_grid.attach(self.disk_read, 1, 1, 1, 1)
        io_grid.attach(self.network_up, 0, 2, 1, 1)
        io_grid.attach(self.disk_write, 1, 2, 1, 1)
        self.surface.pack_start(io_grid, False, False, 0)

        self.surface.pack_start(Gtk.Separator(), False, False, 0)
        countdown_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.countdown_label = self._label("", "周一 · 下班倒计时", "countdown-label")
        countdown_box.pack_start(self.countdown_label, False, False, 0)
        self.countdown_value = self._label("", "--:--:--", "countdown-value", xalign=1)
        countdown_box.pack_end(self.countdown_value, False, False, 0)
        self.surface.pack_start(countdown_box, False, False, 0)

        payday_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.payday_label = self._label("", "发薪倒计时", "countdown-label")
        payday_box.pack_start(self.payday_label, False, False, 0)
        self.payday_value = self._label("", "-- 天", "payday-value", xalign=1)
        payday_box.pack_end(self.payday_value, False, False, 0)
        self.surface.pack_start(payday_box, False, False, 0)

        self.footer = self._label("", "ROOT —  ·  UPTIME —", "footer")
        self.details = self._label("", "等待采集服务…", "details")
        self.surface.pack_start(self.footer, False, False, 0)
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
    def _label(name, text, classes="", xalign=0):
        label = Gtk.Label(label=text, name=name or None, xalign=xalign)
        label.set_selectable(False)
        for class_name in classes.split():
            label.get_style_context().add_class(class_name)
        return label

    def _metric_panel(self, label_text, bar_class):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        panel.get_style_context().add_class("metric-card")
        label = self._label("", label_text, "metric-label")
        value = self._label("", "—", "metric-value")
        meta = self._label("", "等待数据", "metric-meta")
        progress = Gtk.ProgressBar()
        progress.get_style_context().add_class(bar_class)
        panel.pack_start(label, False, False, 0)
        panel.pack_start(value, False, False, 0)
        panel.pack_start(meta, False, False, 0)
        panel.pack_start(progress, False, False, 0)
        return panel, value, meta, progress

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
        temperature_value = cpu.get("temperature")
        temperature = "—°C" if temperature_value is None else f"{temperature_value:.0f}°C"

        cpu_percent = float(cpu.get("percent", 0))
        self.cpu_value.set_text(f"{cpu_percent:.0f}%")
        self.cpu_meta.set_text(f"{temperature}  ·  LOAD {cpu.get('load1', 0)}")
        self.cpu_bar.set_fraction(max(0, min(1, cpu_percent / 100)))

        if gpu:
            gpu_percent = float(gpu.get("percent") or 0)
            gpu_temperature = gpu.get("temperature")
            gpu_temp_text = "—°C" if gpu_temperature is None else f"{gpu_temperature:.0f}°C"
            self.gpu_value.set_text(f"{gpu_percent:.0f}%")
            self.gpu_meta.set_text(
                f"{gpu_temp_text}  ·  {format_gib(gpu.get('memory_used_bytes'))} VRAM"
            )
            self.gpu_bar.set_fraction(max(0, min(1, gpu_percent / 100)))
            vram_used = float(gpu.get("memory_used_bytes") or 0)
            vram_total = float(gpu.get("memory_total_bytes") or 0)
            vram_percent = vram_used * 100 / vram_total if vram_total else 0
            self.gpu_vram_value.set_text(f"{vram_percent:.0f}%")
            self.gpu_vram_bar.set_fraction(max(0, min(1, vram_percent / 100)))
            self.gpu_panel.show()
        else:
            self.gpu_panel.hide()

        memory_percent = float(memory.get("percent", 0))
        self.memory_value.set_text(
            f"{format_gib(memory.get('used_bytes'))} / "
            f"{format_gib(memory.get('total_bytes'))}  ·  {memory_percent:.0f}%"
        )
        self.memory_bar.set_fraction(max(0, min(1, memory_percent / 100)))
        self.network_down.set_text(f"↓  {format_rate(network.get('download_bps'))}")
        self.network_up.set_text(f"↑  {format_rate(network.get('upload_bps'))}")
        self.disk_read.set_text(f"R  {format_rate(disk_io.get('read_bps'))}")
        self.disk_write.set_text(f"W  {format_rate(disk_io.get('write_bps'))}")
        self.footer.set_text(
            f"ROOT {float(root.get('percent', 0)):.0f}%  ·  "
            f"SWAP {float(memory.get('swap_percent', 0)):.0f}%  ·  "
            f"UP {format_uptime(data.get('uptime_seconds'))}"
        )

        if gpu:
            gpu_name = gpu.get("name", "GPU").replace("NVIDIA GeForce ", "")
            power = gpu.get("power_watts")
            power_text = "—W" if power is None else f"{float(power):.1f}W"
            self.details.set_text(
                f"{gpu_name}  ·  {power_text}  ·  VRAM "
                f"{format_gib(gpu.get('memory_used_bytes'))}/"
                f"{format_gib(gpu.get('memory_total_bytes'))}"
            )
        else:
            self.details.set_text("GPU telemetry unavailable")

if __name__ == "__main__":
    SysFloatWindow()
    Gtk.main()
