#!/usr/bin/env bash
# CPU Load Keeper - Linux uninstaller.   sudo /opt/cpuloadkeeper/uninstall.sh [--purge]
# --purge also deletes the reports and settings in /var/lib/cpuloadkeeper.
set -u
if [ "$(id -u)" -ne 0 ]; then exec sudo bash "$0" "$@"; fi
CLIENT_USER="${SUDO_USER:-}"
echo "==> Stopping and removing the service"
systemctl disable --now cpuloadkeeper.service 2>/dev/null || true
rm -f /etc/systemd/system/cpuloadkeeper.service
systemctl daemon-reload 2>/dev/null || true
pkill -f "/opt/cpuloadkeeper/.venv/bin/python -m cpuloadkeeper" 2>/dev/null || true
echo "==> Removing files"
rm -f /usr/local/bin/cpuloadkeeper
if [ -n "$CLIENT_USER" ]; then
    H="$(getent passwd "$CLIENT_USER" | cut -d: -f6)"
    rm -f "$H/.config/autostart/cpuloadkeeper-tray.desktop" "$H/.local/share/applications/cpuloadkeeper.desktop"
fi
rm -rf /opt/cpuloadkeeper
if [ "${1:-}" = "--purge" ]; then rm -rf /var/lib/cpuloadkeeper; echo "Reports and settings deleted."
else echo "Your reports and settings were kept in /var/lib/cpuloadkeeper (use --purge to delete them)."; fi
echo "CPU Load Keeper was uninstalled."
