#!/usr/bin/env bash
# install.sh — Installs sysmon logger as a system-wide systemd service
# Run with: sudo bash install.sh

set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'; BOLD='\033[1m'

info()  { echo -e "${GREEN}[+]${NC} $*"; }
warn()  { echo -e "${YELLOW}[!]${NC} $*"; }
error() { echo -e "${RED}[✗]${NC} $*"; exit 1; }

# ── Root check ────────────────────────────────────────────────────────────────
[[ "$EUID" -eq 0 ]] || error "Please run as root: sudo bash install.sh"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo -e "\n${BOLD}╔══ sysmon Installer ═══════════════════════════════════╗${NC}"
echo -e "${BOLD}║${NC}  System Monitor Logger — CPU/GPU tracking daemon"
echo -e "${BOLD}╚═══════════════════════════════════════════════════════╝${NC}\n"

# ── Dependencies ──────────────────────────────────────────────────────────────
info "Checking dependencies..."

if ! python3 -c "import psutil" 2>/dev/null; then
    warn "psutil not found — installing..."
    if command -v pip3 &>/dev/null; then
        pip3 install psutil --break-system-packages 2>/dev/null || pip3 install psutil
    else
        apt-get install -y python3-psutil || error "Could not install psutil. Run: pip3 install psutil"
    fi
fi
info "psutil ✓"

# Check for GPU tools (optional, non-fatal)
if command -v nvidia-smi &>/dev/null; then
    info "nvidia-smi found ✓ — NVIDIA GPU tracking enabled"
elif command -v rocm-smi &>/dev/null; then
    info "rocm-smi found ✓ — AMD GPU tracking enabled"
else
    warn "No GPU tools found (nvidia-smi / rocm-smi) — GPU metrics will show N/A"
    warn "For NVIDIA: install nvidia-utils. For AMD: install rocm-smi."
fi

# ── Install files ─────────────────────────────────────────────────────────────
info "Installing to /opt/sysmon/ ..."
install -d /opt/sysmon
install -m 644 "$SCRIPT_DIR/sysmon_logger.py" /opt/sysmon/sysmon_logger.py
install -m 755 "$SCRIPT_DIR/sysmon_view.py"   /opt/sysmon/sysmon_view.py

# Symlink viewer so all users can run: sysmon-view
ln -sf /opt/sysmon/sysmon_view.py /usr/local/bin/sysmon-view
info "Command 'sysmon-view' installed → /usr/local/bin/sysmon-view"

# ── Log directory ─────────────────────────────────────────────────────────────
info "Creating log directory /var/log/sysmon/ ..."
install -d -m 755 /var/log/sysmon

# Make logs readable by all users (collected by root, readable by anyone)
chmod 755 /var/log/sysmon

# ── logrotate config ──────────────────────────────────────────────────────────
info "Installing logrotate config..."
cat > /etc/logrotate.d/sysmon << 'EOF'
/var/log/sysmon/sysmon.log {
    daily
    rotate 14
    compress
    delaycompress
    missingok
    notifempty
    create 644 root root
    postrotate
        systemctl reload-or-restart sysmon || true
    endscript
}
EOF

# ── systemd service ───────────────────────────────────────────────────────────
info "Installing systemd service..."
install -m 644 "$SCRIPT_DIR/sysmon.service" /etc/systemd/system/sysmon.service

systemctl daemon-reload
systemctl enable sysmon
systemctl restart sysmon

sleep 2

# ── Verify ────────────────────────────────────────────────────────────────────
if systemctl is-active --quiet sysmon; then
    info "Service is running ✓"
else
    warn "Service may not have started cleanly. Check: sudo journalctl -u sysmon -n 30"
fi

echo ""
echo -e "${BOLD}╔══ Installation Complete ═══════════════════════════════╗${NC}"
echo -e "${BOLD}║${NC}"
echo -e "${BOLD}║${NC}  View live stats:       ${GREEN}sysmon-view${NC}"
echo -e "${BOLD}║${NC}  Watch continuously:    ${GREEN}sysmon-view --watch${NC}"
echo -e "${BOLD}║${NC}  View history table:    ${GREEN}sysmon-view --history${NC}"
echo -e "${BOLD}║${NC}"
echo -e "${BOLD}║${NC}  Service management:"
echo -e "${BOLD}║${NC}    Status:   sudo systemctl status sysmon"
echo -e "${BOLD}║${NC}    Logs:     sudo journalctl -u sysmon -f"
echo -e "${BOLD}║${NC}    Stop:     sudo systemctl stop sysmon"
echo -e "${BOLD}║${NC}    Restart:  sudo systemctl restart sysmon"
echo -e "${BOLD}║${NC}"
echo -e "${BOLD}║${NC}  Data files:"
echo -e "${BOLD}║${NC}    Latest:   /var/log/sysmon/sysmon_latest.json"
echo -e "${BOLD}║${NC}    History:  /var/log/sysmon/sysmon_history.jsonl"
echo -e "${BOLD}║${NC}    Daemon log: /var/log/sysmon/sysmon.log"
echo -e "${BOLD}╚══════════════════════════════════════════════════════╝${NC}"
echo ""
