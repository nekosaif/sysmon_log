#!/usr/bin/env bash
# uninstall.sh — Removes sysmon completely
set -euo pipefail
[[ "$EUID" -eq 0 ]] || { echo "Run as root: sudo bash uninstall.sh"; exit 1; }

echo "[*] Stopping and disabling sysmon service..."
systemctl stop sysmon    2>/dev/null || true
systemctl disable sysmon 2>/dev/null || true

echo "[*] Removing files..."
rm -f /etc/systemd/system/sysmon.service
rm -f /usr/local/bin/sysmon-view
rm -rf /opt/sysmon
rm -f /etc/logrotate.d/sysmon

systemctl daemon-reload

echo ""
read -rp "Remove log data at /var/log/sysmon/? [y/N] " yn
if [[ "$yn" =~ ^[Yy]$ ]]; then
    rm -rf /var/log/sysmon
    echo "[*] Log data removed."
else
    echo "[*] Log data kept at /var/log/sysmon/"
fi

echo "[✓] sysmon uninstalled."
