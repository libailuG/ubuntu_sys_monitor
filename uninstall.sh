#!/usr/bin/env bash
set -euo pipefail

EXTENSION_UUID="sysfloat@local"
EXTENSION_DIR="${HOME}/.local/share/gnome-shell/extensions/${EXTENSION_UUID}"
DAEMON_DIR="${HOME}/.local/lib/sysfloat"
SERVICE_FILE="${HOME}/.config/systemd/user/sysfloat.service"

if command -v gnome-extensions >/dev/null 2>&1; then
    gnome-extensions disable "${EXTENSION_UUID}" 2>/dev/null || true
fi
systemctl --user disable --now sysfloat.service 2>/dev/null || true
systemctl --user disable --now sysfloat-window.service 2>/dev/null || true

rm -rf -- "${EXTENSION_DIR}" "${DAEMON_DIR}"
rm -f -- "${SERVICE_FILE}"
rm -f -- "${HOME}/.config/systemd/user/sysfloat-window.service"
rm -f -- "${HOME}/.local/bin/sysfloatctl"
systemctl --user daemon-reload

echo "SysFloat 已卸载。用户配置保留在 ~/.config/sysfloat。"
