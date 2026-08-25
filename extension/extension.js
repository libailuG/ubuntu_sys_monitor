const { Clutter, Gio, GLib, St } = imports.gi;
const Main = imports.ui.main;

const BUS_NAME = 'io.github.sysfloat.Monitor';
const OBJECT_PATH = '/io/github/sysfloat/Monitor';
const INTERFACE = 'io.github.sysfloat.Monitor';

const Proxy = Gio.DBusProxy.makeProxyWrapper(`
<node>
  <interface name="${INTERFACE}">
    <method name="GetSnapshot">
      <arg type="s" name="snapshot" direction="out"/>
    </method>
    <signal name="Snapshot">
      <arg type="s" name="snapshot"/>
    </signal>
  </interface>
</node>`);

function formatRate(value) {
    const units = ['B/s', 'K/s', 'M/s', 'G/s'];
    let amount = Number(value) || 0;
    let unit = 0;
    while (amount >= 1024 && unit < units.length - 1) {
        amount /= 1024;
        unit++;
    }
    const digits = amount >= 100 || unit === 0 ? 0 : 1;
    return `${amount.toFixed(digits)}${units[unit]}`;
}

function formatGiB(value) {
    return `${((Number(value) || 0) / 1073741824).toFixed(1)}G`;
}

function formatUptime(seconds) {
    const totalMinutes = Math.floor((Number(seconds) || 0) / 60);
    const days = Math.floor(totalMinutes / 1440);
    const hours = Math.floor((totalMinutes % 1440) / 60);
    const minutes = totalMinutes % 60;
    return days > 0 ? `${days}天 ${hours}小时` : `${hours}小时 ${minutes}分`;
}

class SysFloat {
    constructor() {
        this._expanded = false;
        this._signals = [];

        this.actor = new St.BoxLayout({
            vertical: true,
            style_class: 'sysfloat-container',
            reactive: true,
            can_focus: true,
            track_hover: true,
        });

        this._header = new St.Label({
            text: 'SYSFLOAT',
            style_class: 'sysfloat-header',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._cpu = this._newRow();
        this._memory = this._newRow();
        this._gpu = this._newRow();
        this._network = this._newRow();
        this._disk = this._newRow();
        this._details = this._newRow('sysfloat-details');

        this.actor.add_child(this._header);
        this.actor.add_child(this._cpu);
        this.actor.add_child(this._memory);
        this.actor.add_child(this._gpu);
        this.actor.add_child(this._network);
        this.actor.add_child(this._disk);
        this.actor.add_child(this._details);
        this._details.hide();

        this._signals.push([
            this.actor,
            this.actor.connect('button-press-event', () => {
                this._expanded = !this._expanded;
                this._details.visible = this._expanded;
                GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                    this._position();
                    return GLib.SOURCE_REMOVE;
                });
                return Clutter.EVENT_STOP;
            }),
        ]);

        Main.layoutManager.addChrome(this.actor, {
            affectsStruts: false,
            trackFullscreen: true,
        });

        this._signals.push([
            Main.layoutManager,
            Main.layoutManager.connect('monitors-changed', () => this._position()),
        ]);
        this._signals.push([
            this.actor,
            this.actor.connect('notify::allocation', () => this._position()),
        ]);

        this._setOffline();
        this._connectProxy();
        this._position();
    }

    _newRow(extraClass = '') {
        return new St.Label({
            text: '—',
            style_class: `sysfloat-row ${extraClass}`,
            x_align: Clutter.ActorAlign.START,
        });
    }

    _connectProxy() {
        try {
            this._proxy = new Proxy(
                Gio.DBus.session,
                BUS_NAME,
                OBJECT_PATH,
                (proxy, error) => {
                    if (error) {
                        logError(error, 'SysFloat D-Bus connection failed');
                        this._setOffline();
                        return;
                    }
                    this._proxySignal = proxy.connectSignal('Snapshot', (_p, _sender, [json]) => {
                        this._update(json);
                    });
                    proxy.GetSnapshotRemote((result, callError) => {
                        if (callError) {
                            this._setOffline();
                            return;
                        }
                        this._update(result[0]);
                    });
                }
            );
        } catch (error) {
            logError(error, 'SysFloat proxy creation failed');
            this._setOffline();
        }
    }

    _setOffline() {
        this._header.text = 'SYSFLOAT · 离线';
        this._cpu.text = '等待采集服务…';
        this._memory.text = 'MEM   —';
        this._gpu.text = 'GPU   —';
        this._network.text = 'NET   —';
        this._disk.text = 'DISK  —';
        this._details.text = 'systemctl --user restart sysfloat';
    }

    _update(json) {
        let data;
        try {
            data = JSON.parse(json);
        } catch (error) {
            logError(error, 'SysFloat received invalid JSON');
            return;
        }

        const cpu = data.cpu || {};
        const memory = data.memory || {};
        const gpu = data.gpu;
        const network = data.network || {};
        const diskIo = data.disk_io || {};
        const root = data.root_disk || {};
        const temperature = cpu.temperature === null || cpu.temperature === undefined
            ? '—°C'
            : `${Number(cpu.temperature).toFixed(0)}°C`;

        this._header.text = 'SYSFLOAT · 运行中';
        this._cpu.text = `CPU   ${Number(cpu.percent || 0).toFixed(0).padStart(3)}%   ${temperature}   L ${cpu.load1 || 0}`;
        this._memory.text = `MEM   ${Number(memory.percent || 0).toFixed(0).padStart(3)}%   ${formatGiB(memory.used_bytes)}/${formatGiB(memory.total_bytes)}`;
        if (gpu) {
            const gpuTemperature = gpu.temperature === null || gpu.temperature === undefined
                ? '—°C'
                : `${Number(gpu.temperature).toFixed(0)}°C`;
            this._gpu.text = `GPU   ${Number(gpu.percent || 0).toFixed(0).padStart(3)}%   ${gpuTemperature}   ${formatGiB(gpu.memory_used_bytes)}/${formatGiB(gpu.memory_total_bytes)}`;
            this._gpu.show();
        } else {
            this._gpu.hide();
        }
        this._network.text = `NET   ↓${formatRate(network.download_bps)}   ↑${formatRate(network.upload_bps)}`;
        this._disk.text = `DISK  R ${formatRate(diskIo.read_bps)}   W ${formatRate(diskIo.write_bps)}`;
        const gpuDetail = gpu
            ? `\n${String(gpu.name || 'GPU').replace('NVIDIA GeForce ', '')}   ${gpu.power_watts === null || gpu.power_watts === undefined ? '—W' : `${Number(gpu.power_watts).toFixed(1)}W`}`
            : '';
        this._details.text = `根分区 ${Number(root.percent || 0).toFixed(0)}%   Swap ${Number(memory.swap_percent || 0).toFixed(0)}%\n已运行 ${formatUptime(data.uptime_seconds)}${gpuDetail}`;

        this.actor.remove_style_class_name('sysfloat-warning');
        this.actor.remove_style_class_name('sysfloat-critical');
        const highest = Math.max(Number(cpu.percent || 0), Number(memory.percent || 0), Number(root.percent || 0), Number((gpu || {}).percent || 0));
        const temp = Math.max(Number(cpu.temperature || 0), Number((gpu || {}).temperature || 0));
        if (highest >= 95 || temp >= 90)
            this.actor.add_style_class_name('sysfloat-critical');
        else if (highest >= 80 || temp >= 80)
            this.actor.add_style_class_name('sysfloat-warning');
    }

    _position() {
        if (!this.actor || !Main.layoutManager.primaryMonitor)
            return;
        const monitor = Main.layoutManager.primaryMonitor;
        const margin = 18;
        const width = this.actor.width || 280;
        this.actor.set_position(
            Math.max(monitor.x + margin, monitor.x + monitor.width - width - margin),
            monitor.y + Main.panel.height + margin
        );
    }

    destroy() {
        if (this._proxy && this._proxySignal)
            this._proxy.disconnectSignal(this._proxySignal);
        for (const [object, id] of this._signals) {
            if (id)
                object.disconnect(id);
        }
        this._signals = [];
        if (this.actor) {
            Main.layoutManager.removeChrome(this.actor);
            this.actor.destroy();
            this.actor = null;
        }
        this._proxy = null;
    }
}

let sysFloat = null;

function init() {
}

function enable() {
    sysFloat = new SysFloat();
}

function disable() {
    if (sysFloat) {
        sysFloat.destroy();
        sysFloat = null;
    }
}
