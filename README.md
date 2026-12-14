# SysFloat 系统监控悬浮窗

SysFloat 是一个面向 Ubuntu 桌面的轻量系统状态悬浮窗。系统指标由普通用户权限
运行的 Python 后台服务采集，通过会话 D-Bus 推送给 GTK 3 悬浮前端。

当前版本在以下环境完成开发和实机验证：

| 项目 | 已验证环境 |
| --- | --- |
| 操作系统 | Ubuntu 22.04 LTS |
| 内核 | Linux 6.8 |
| 桌面 | GNOME Shell 42.9 |
| 显示协议 | X11/Xorg |
| Python | Ubuntu 系统 Python 3 + PyGObject |
| GPU | NVIDIA GeForce RTX 4070 Ti SUPER |

运行时不需要 root 权限。只有在目标机器缺少系统依赖、需要通过 `apt` 安装软件包
时才需要 `sudo`。

## 功能

- CPU 使用率、温度和 1/5/15 分钟负载
- NVIDIA GPU 使用率、温度、功耗和显存占用
- GPU 核心占用与 VRAM 占用双进度条
- 内存、Swap 和根分区使用率
- 全局网络上传、下载速度
- 块设备实时读写速度
- 系统运行时间
- 同行显示星期与每日下班倒计时，默认倒数到本地时间 18:00
- 每月发薪倒计时，默认发薪日为每月15日
- 左键拖动并持久化窗口位置
- 可切换的 X11 鼠标穿透
- 用户登录图形桌面后由 systemd user service 自动启动

## 架构

```text
/proc、/sys、nvidia-smi
          │
          ▼
sysfloat.service
Python 指标采集器
          │
          │ D-Bus 会话总线
          ▼
sysfloat-window.service
GTK 3 悬浮窗口
```

D-Bus 接口定义如下：

| 项目 | 值 |
| --- | --- |
| Bus name | `io.github.sysfloat.Monitor` |
| Object path | `/io/github/sysfloat/Monitor` |
| Interface | `io.github.sysfloat.Monitor` |
| 方法 | `GetSnapshot() -> JSON string` |
| 信号 | `Snapshot(JSON string)` |

采集服务每个刷新周期广播一次 `Snapshot`。前端只负责展示，不直接读取硬件文件，
因此可以在不改 UI 的情况下替换采集端，也可以为同一接口增加其他前端。

## 环境要求

### 必需条件

- Linux 系统提供 `/proc` 和 `/sys`。
- 桌面会话支持用户级 D-Bus 和 systemd user service。
- Python 3，且包含 PyGObject、GTK 3 和 Pycairo 绑定。
- X11/Xorg：当前 GTK 前端的精确定位、置顶和鼠标穿透依赖 X11。
- 用户目录可写：`~/.local` 和 `~/.config`。

Ubuntu/Debian 系可使用以下命令安装基础依赖：

```bash
sudo apt update
sudo apt install python3 python3-gi python3-cairo gir1.2-gtk-3.0 dbus-user-session
```

验证依赖：

```bash
/usr/bin/python3 -c 'import cairo, gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk, Gio; print("依赖正常")'
```

项目明确使用 `/usr/bin/python3`，避免 Conda、pyenv 或自定义 Python 缺少 Ubuntu 的
`python3-gi` 模块。

### NVIDIA GPU 要求

GPU 指标是可选功能。显示 NVIDIA GPU 指标需要：

- 正常工作的 NVIDIA 专有驱动；
- `nvidia-smi` 位于 `PATH`；
- 当前用户可以执行 `nvidia-smi`。

验证命令：

```bash
nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader,nounits
```

若命令不存在，请安装与当前驱动版本匹配的 Ubuntu `nvidia-utils-*` 软件包。若命令
失败，应先修复 NVIDIA 驱动；SysFloat 会在获取不到数据时自动隐藏 GPU 卡片，
不会影响 CPU、内存等其他指标。

当前采集器优先显示 `nvidia-smi` 返回的第一块 GPU。Intel 核显和 AMD GPU 暂未
实现利用率采集；移植到这些设备时参见“GPU 后端移植”。

## X11、Wayland 与其他桌面

### X11/Xorg

这是当前推荐和完整支持的运行方式，支持：

- 指定和保存屏幕坐标；
- 始终置顶；
- 跨工作区显示；
- 鼠标穿透；
- 无需重启 GNOME Shell即可更新 GTK 前端。

检查当前会话：

```bash
echo "$XDG_SESSION_TYPE"
```

输出应为 `x11`。

### GNOME Wayland

GNOME Wayland 不允许普通 GTK 顶层窗口可靠控制全局坐标、堆叠顺序和 X11 输入
区域，因此以下功能不保证生效：精确定位、强制置顶、鼠标穿透。

仓库中的 `extension/` 提供 GNOME Shell 42～44 的旧式 GJS 扩展前端，但安装脚本
默认禁用它，防止与 GTK 前端重复显示。需要在 GNOME Wayland 下试用扩展时：

```bash
systemctl --user disable --now sysfloat-window.service
gnome-extensions enable sysfloat@local
```

新复制的扩展可能要注销并重新登录后才会被 GNOME Shell 首次识别。扩展仍依赖
`sysfloat.service` 提供数据。

GNOME 45 及更高版本改用了 ES Module 扩展格式，当前 `extension/extension.js`
不能直接使用，需要先完成 GJS API 迁移。GTK 前端与采集服务不受这一扩展格式
变化影响。

### KDE、Xfce 等桌面

- 在 X11 会话中，GTK 前端通常可以运行，但置顶和跨工作区行为由窗口管理器决定。
- 在 KDE Wayland 中，应考虑 KWin 窗口规则或 `layer-shell-qt` 前端。
- 在 wlroots 系桌面中，可将前端改为 `gtk-layer-shell`。
- 非 GNOME 环境可能没有 `graphical-session.target`；必要时将窗口服务的安装目标
  改为 `default.target`，或使用桌面环境的自启动机制。

## 快速安装

项目可以放在任意目录，安装脚本没有硬编码源码路径。本机示例：

```bash
cd /home/libai/14_sys_monitor
chmod +x install.sh uninstall.sh sysfloatctl
./install.sh
```

安装脚本会：

1. 将采集器和 GTK 前端复制到 `~/.local/lib/sysfloat/`；
2. 将 `sysfloatctl` 复制到 `~/.local/bin/`；
3. 安装两个 systemd 用户服务；
4. 创建默认配置，但不覆盖已有用户配置；
5. 启用并重启采集服务和窗口服务；
6. 复制但禁用可选的 GNOME Shell 扩展。

如果终端提示找不到 `sysfloatctl`，将用户 bin 目录加入 `PATH`：

```bash
export PATH="$HOME/.local/bin:$PATH"
```

若要永久生效，将上述语句加入 `~/.bashrc`。

## 使用方法

### 移动和展开

鼠标穿透关闭时：

- 按住鼠标左键拖动窗口；
- 松开后自动保存位置；
- 紧凑视图显示 CPU、GPU、RAM、VRAM 四行指标、网络上下行、磁盘读写和两项倒计时。
- 单击可展开或收起负载、内存总量、根分区、Swap、运行时间、显卡型号、显存总量和功耗。

### 鼠标穿透

```bash
sysfloatctl passthrough on
sysfloatctl passthrough off
sysfloatctl status
```

启用穿透后，鼠标事件会传递给下方应用。可用 `sysfloatctl status` 查看状态。此时不能
直接点击或拖动悬浮窗，需要先执行 `sysfloatctl passthrough off`。

### 服务管理

```bash
# 查看状态
systemctl --user status sysfloat.service
systemctl --user status sysfloat-window.service

# 启动
systemctl --user start sysfloat.service sysfloat-window.service

# 停止悬浮窗，但保留采集服务
systemctl --user stop sysfloat-window.service

# 重启
systemctl --user restart sysfloat.service sysfloat-window.service

# 实时查看日志
journalctl --user -u sysfloat.service -f
journalctl --user -u sysfloat-window.service -f
```

### 更新程序

覆盖源码后重新运行安装脚本即可。已有配置不会被覆盖，服务会自动重启：

```bash
cd /path/to/14_sys_monitor
./install.sh
```

### 卸载

```bash
cd /path/to/14_sys_monitor
./uninstall.sh
```

卸载会删除已安装的程序、服务和扩展，但故意保留 `~/.config/sysfloat/`，以便以后
恢复窗口位置与设置。确认不再需要时可自行备份后删除该配置目录。

## 配置文件

### 采集配置

路径：`~/.config/sysfloat/config.json`

首次安装内容：

```json
{
  "refresh_interval": 1.0,
  "work_end_time": "18:00",
  "payday_day": 15,
  "temperature_warn": 80,
  "temperature_critical": 90
}
```

字段说明：

| 字段 | 类型 | 默认值 | 当前状态 |
| --- | --- | --- | --- |
| `refresh_interval` | 秒，浮点数 | `1.0` | 已生效，范围会限制在 0.25～10 秒 |
| `work_end_time` | `HH:MM` 字符串 | `18:00` | 已生效，使用系统本地时间；到点后显示“已下班” |
| `payday_day` | 1～31 整数 | `15` | 已生效；发薪日当天显示“今天发薪” |
| `temperature_warn` | 摄氏度 | `80` | 预留；当前 GTK 前端阈值仍固定为 80°C |
| `temperature_critical` | 摄氏度 | `90` | 预留；当前 GTK 前端阈值仍固定为 90°C |

修改配置后重启采集服务和窗口服务：

```bash
systemctl --user restart sysfloat.service sysfloat-window.service
```

刷新间隔越短，界面变化越及时，但 `nvidia-smi` 查询次数和总体开销也越高。一般
桌面使用建议保持 1 秒；不需要高实时性时可设置为 2～5 秒。

### 窗口配置

路径：`~/.config/sysfloat/window.json`

示例：

```json
{
  "x": 1200,
  "y": 48,
  "click_through": true
}
```

`x`、`y` 由拖动操作自动更新；`click_through` 建议通过 `sysfloatctl` 修改。窗口跑到
屏幕外时，可以先备份并移走此文件，再重启窗口服务以恢复默认右上角位置：

```bash
mv ~/.config/sysfloat/window.json ~/.config/sysfloat/window.json.bak
systemctl --user restart sysfloat-window.service
```

## 安装后的文件位置

| 用途 | 路径 |
| --- | --- |
| 采集器 | `~/.local/lib/sysfloat/sysfloat_daemon.py` |
| GTK 前端 | `~/.local/lib/sysfloat/sysfloat_window.py` |
| 控制命令 | `~/.local/bin/sysfloatctl` |
| 采集服务 | `~/.config/systemd/user/sysfloat.service` |
| 窗口服务 | `~/.config/systemd/user/sysfloat-window.service` |
| 采集配置 | `~/.config/sysfloat/config.json` |
| 窗口配置 | `~/.config/sysfloat/window.json` |
| GNOME 扩展 | `~/.local/share/gnome-shell/extensions/sysfloat@local/` |

## 移植到另一台 Ubuntu 机器

### 1. 打包或复制源码

需要复制整个项目目录，至少保留：

```text
daemon/
frontend/
extension/
systemd/
config.example.json
install.sh
uninstall.sh
sysfloatctl
README.md
```

用户配置不在源码目录中。如果希望保留原窗口位置和穿透设置，另行复制：

```text
~/.config/sysfloat/
```

多显示器布局不同时，不建议复制 `window.json` 中的 `x`、`y`。

### 2. 在目标机检查环境

```bash
cat /etc/os-release
echo "$XDG_SESSION_TYPE"
gnome-shell --version 2>/dev/null || true
/usr/bin/python3 --version
systemctl --user is-system-running
```

然后安装“环境要求”中列出的依赖并验证 `nvidia-smi`。

### 3. 安装并验证

```bash
cd /path/to/14_sys_monitor
./install.sh
systemctl --user is-active sysfloat.service sysfloat-window.service
sysfloatctl status
```

验证采集服务是否返回 JSON：

```bash
gdbus call --session \
  --dest io.github.sysfloat.Monitor \
  --object-path /io/github/sysfloat/Monitor \
  --method io.github.sysfloat.Monitor.GetSnapshot
```

### 4. 根据目标环境调整

- 分辨率或显示器布局不同：不要复制旧的 `x`、`y`，重新拖动定位。
- 没有 NVIDIA GPU：无需修改，GPU 卡片会自动隐藏。
- 使用 GNOME Wayland：参照前述 Wayland 说明切换到扩展前端。
- 使用 GNOME 45+：迁移扩展到 ES Module，或在 X11/XWayland 下继续用 GTK 前端。
- 没有 systemd user session：改用桌面自启动文件运行两个 Python 程序。

## GPU 后端移植

GPU 采集位于 `daemon/sysfloat_daemon.py` 的 `MetricsCollector._gpu()`。当前实现调用：

```text
nvidia-smi --query-gpu=...
```

返回的数据结构如下，其他 GPU 后端只要保持这些字段即可复用现有 UI：

```json
{
  "index": 0,
  "name": "NVIDIA GeForce RTX 4070 Ti SUPER",
  "percent": 35.0,
  "memory_used_bytes": 869269504,
  "memory_total_bytes": 17171480576,
  "temperature": 38.0,
  "power_watts": 13.6
}
```

常见移植方向：

- AMD：读取 `/sys/class/drm/card*/device/gpu_busy_percent`、VRAM sysfs 或使用 ROCm SMI；
- Intel：读取对应 i915/xe sysfs，或解析 `intel_gpu_top`；
- 多 NVIDIA GPU：让 `_gpu()` 返回指定索引，或扩展协议为 GPU 数组并增加切换逻辑。

所有外部命令都应设置超时并允许失败，避免驱动异常时阻塞整个指标刷新循环。

## 故障排查

### 后台正常但没有窗口

```bash
systemctl --user status sysfloat-window.service
journalctl --user -u sysfloat-window.service --since "10 minutes ago"
systemctl --user show-environment | grep -E 'DISPLAY|XAUTHORITY|XDG_SESSION_TYPE'
```

如果 systemd 用户管理器没有桌面环境变量，在图形终端中执行：

```bash
systemctl --user import-environment DISPLAY XAUTHORITY XDG_SESSION_TYPE
systemctl --user restart sysfloat-window.service
```

### D-Bus 服务不可用

```bash
systemctl --user restart sysfloat.service
journalctl --user -u sysfloat.service -n 100 --no-pager
```

确认命令是在图形登录用户自己的终端中运行，而不是通过 `sudo` 或另一个用户运行。

### GPU 卡片不显示

```bash
command -v nvidia-smi
nvidia-smi
journalctl --user -u sysfloat.service -n 100 --no-pager
```

`nvidia-smi` 返回失败通常意味着驱动、内核模块或权限问题，不是 GTK 前端问题。

### 鼠标无法操作悬浮窗

先检查是否启用了穿透：

```bash
sysfloatctl status
sysfloatctl passthrough off
```

### 修改源码后界面没有变化

不要只修改 `frontend/` 下的源码，因为服务实际运行的是安装副本。重新执行：

```bash
./install.sh
```

或手动复制后重启对应服务。

## 项目结构

```text
14_sys_monitor/
├── daemon/
│   └── sysfloat_daemon.py       # 指标采集与 D-Bus 服务
├── frontend/
│   └── sysfloat_window.py       # GTK 3/X11 悬浮前端
├── extension/
│   ├── extension.js             # GNOME Shell 42～44 可选前端
│   ├── metadata.json
│   └── stylesheet.css
├── systemd/
│   ├── sysfloat.service         # 用户级采集服务
│   └── sysfloat-window.service  # 用户级窗口服务
├── config.example.json
├── install.sh
├── uninstall.sh
├── sysfloatctl
└── README.md
```

## 资源与权限说明

- 采集器只读取 `/proc`、`/sys`，并执行只读的 `nvidia-smi` 查询。
- 程序不监听 TCP/UDP 端口，不向网络发送指标。
- D-Bus 服务仅发布在当前用户的会话总线上。
- 窗口位置和设置只写入 `~/.config/sysfloat/`。
- 默认不保存历史指标，退出服务后实时样本不会保留。
