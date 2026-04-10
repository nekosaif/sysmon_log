# sysmon — System Monitor Logger

Lightweight daemon that logs **CPU usage, CPU temp, GPU usage, GPU temp,
top 5 CPU processes, and top 5 GPU processes** every 5 seconds.

Runs as a **systemd service** (auto-starts on boot, available to all users).

---

## Quick install

```bash
git clone <repo>   # or copy the sysmon/ folder
cd sysmon
sudo bash install.sh
```

---

## Usage

| Command | Description |
|---|---|
| `sysmon-view` | Show latest snapshot |
| `sysmon-view --watch` | Live-refresh every 3 s (like htop) |
| `sysmon-view --history` | Last 20 rows as a table |

---

## Service management

```bash
sudo systemctl status sysmon      # is it running?
sudo systemctl restart sysmon     # restart
sudo journalctl -u sysmon -f      # tail the daemon log
```

---

## Data files

| Path | Contents |
|---|---|
| `/var/log/sysmon/sysmon_latest.json` | Latest sample (overwritten each interval) |
| `/var/log/sysmon/sysmon_history.jsonl` | Rolling 24 h history (one JSON line per sample) |
| `/var/log/sysmon/sysmon.log` | Daemon application log |

The history file keeps the last **17 280 samples** (24 h × 3600 s / 5 s).

---

## Configuration

Edit the constants at the top of `/opt/sysmon/sysmon_logger.py`:

```python
INTERVAL_SEC = 5     # sampling interval in seconds
TOP_N        = 5     # how many top processes to track
HISTORY_MAX  = 241920 # lines to keep in history (241920 = 7d @ 24h @ 5s)
```

Then restart: `sudo systemctl restart sysmon`

---

## GPU support

| GPU vendor | Tool required |
|---|---|
| NVIDIA | `nvidia-smi` (comes with nvidia-utils) |
| AMD | `rocm-smi` (install ROCm) |
| Intel / none | GPU columns show `N/A` |

---

## Requirements

- Python 3.8+
- `psutil` (`pip3 install psutil` or `apt install python3-psutil`)
- `nvidia-smi` or `rocm-smi` for GPU metrics (optional)
- systemd (standard on Ubuntu 18.04+)
