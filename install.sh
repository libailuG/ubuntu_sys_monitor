#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXTENSION_UUID="sysfloat@local"
EXTENSION_DIR="${HOME}/.local/share/gnome-shell/extensions/${EXTENSION_UUID}"
DAEMON_DIR="${HOME}/.local/lib/sysfloat"
SERVICE_DIR="${HOME}/.config/systemd/user"
CONFIG_DIR="${HOME}/.config/sysfloat"
BIN_DIR="${HOME}/.local/bin"

install -d "${EXTENSION_DIR}" "${DAEMON_DIR}" "${SERVICE_DIR}" "${CONFIG_DIR}" "${BIN_DIR}"
install -m 0644 "${PROJECT_DIR}/extension/metadata.json" "${EXTENSION_DIR}/metadata.json"
install -m 0644 "${PROJECT_DIR}/extension/extension.js" "${EXTENSION_DIR}/extension.js"
install -m 0644 "${PROJECT_DIR}/extension/stylesheet.css" "${EXTENSION_DIR}/stylesheet.css"
install -m 0755 "${PROJECT_DIR}/daemon/sysfloat_daemon.py" "${DAEMON_DIR}/sysfloat_daemon.py"
install -m 0755 "${PROJECT_DIR}/frontend/sysfloat_window.py" "${DAEMON_DIR}/sysfloat_window.py"
install -m 0644 "${PROJECT_DIR}/systemd/sysfloat.service" "${SERVICE_DIR}/sysfloat.service"
install -m 0644 "${PROJECT_DIR}/systemd/sysfloat-window.service" "${SERVICE_DIR}/sysfloat-window.service"
install -m 0755 "${PROJECT_DIR}/sysfloatctl" "${BIN_DIR}/sysfloatctl"

if [[ ! -f "${CONFIG_DIR}/config.json" ]]; then
    install -m 0644 "${PROJECT_DIR}/config.example.json" "${CONFIG_DIR}/config.json"
fi

systemctl --user daemon-reload
systemctl --user enable sysfloat.service
systemctl --user enable sysfloat-window.service
# restart also starts an inactive service and guarantees that copied updates
# take effect when the installer is run again.
systemctl --user restart sysfloat.service
systemctl --user restart sysfloat-window.service

if command -v gnome-extensions >/dev/null 2>&1; then
    gnome-extensions disable "${EXTENSION_UUID}" 2>/dev/null || true
fi

# The GTK window is the active frontend on this X11 installation. Keep the
# optional Shell extension disabled to avoid two overlays after a later login.
if command -v gsettings >/dev/null 2>&1; then
    CURRENT_EXTENSIONS="$(gsettings get org.gnome.shell enabled-extensions 2>/dev/null || echo '[]')"
    UPDATED_EXTENSIONS="$(/usr/bin/python3 - "${CURRENT_EXTENSIONS}" "${EXTENSION_UUID}" <<'PY'
import ast
import sys

try:
    extensions = ast.literal_eval(sys.argv[1])
except (SyntaxError, ValueError):
    extensions = []
uuid = sys.argv[2]
extensions = [item for item in extensions if item != uuid]
print(repr(extensions))
PY
)"
    gsettings set org.gnome.shell enabled-extensions "${UPDATED_EXTENSIONS}" 2>/dev/null || true
fi

echo "SysFloat 已安装，采集服务已启动。"
echo "GTK 悬浮窗已启动；可选的 GNOME 扩展源码已保留但未启用。"
echo "服务状态：systemctl --user status sysfloat.service"
