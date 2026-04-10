#!/usr/bin/env python3
"""
sysmon_logger.py — System Monitor Logger Daemon
Data sources:
  CPU usage   → /proc/stat          (same as btop)
  CPU temp    → /sys/class/thermal  (same as btop)
  RAM         → /proc/meminfo       (same as btop)
  Top CPU     → /proc/[pid]/stat    (same as btop)
  GPU/VRAM    → nvidia-smi dmon     (same as nvtop)
  Top GPU     → nvidia-smi pmon     (same as nvtop)
"""

import json
import os
import re
import time
import logging
import signal
import subprocess
import threading
from datetime import datetime
from pathlib import Path

# ── Config ────────────────────────────────────────────────────────────────────
LOG_DIR       = Path("/var/log/sysmon")
LOG_FILE      = LOG_DIR / "sysmon.log"
DATA_FILE     = LOG_DIR / "sysmon_latest.json"
HISTORY_FILE  = LOG_DIR / "sysmon_history.jsonl"
INTERVAL_SEC  = 5
HISTORY_MAX   = 241920   # 7d @ 24 h @ 5 s
TOP_N         = 5

# ── Logging ───────────────────────────────────────────────────────────────────
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(LOG_FILE), level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("sysmon")

# ── Shutdown ──────────────────────────────────────────────────────────────────
_running = True

def _handle_signal(sig, frame):
    global _running
    logger.info(f"Signal {sig} received — shutting down.")
    _running = False

signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT,  _handle_signal)


# ══════════════════════════════════════════════════════════════════════════════
# CPU usage — /proc/stat  (same source as btop)
# ══════════════════════════════════════════════════════════════════════════════

class ProcStatCPU:
    """Compute system-wide CPU % from successive /proc/stat reads."""

    def __init__(self):
        self._prev = self._read()

    @staticmethod
    def _read():
        with open("/proc/stat") as f:
            line = f.readline()          # aggregate "cpu  user nice system idle ..."
        vals  = [int(v) for v in line.split()[1:]]
        idle  = vals[3] + (vals[4] if len(vals) > 4 else 0)   # idle + iowait
        return sum(vals), idle

    def percent(self) -> float:
        cur = self._read()
        d_total = cur[0] - self._prev[0]
        d_idle  = cur[1] - self._prev[1]
        self._prev = cur
        if d_total == 0:
            return 0.0
        return round((1.0 - d_idle / d_total) * 100.0, 1)


# ══════════════════════════════════════════════════════════════════════════════
# CPU temperature — /sys/class/thermal + /sys/class/hwmon  (same as btop)
# ══════════════════════════════════════════════════════════════════════════════

def _cpu_temp():
    # Method 1: thermal_zone* (generic — works on most boards)
    tz_root = Path("/sys/class/thermal")
    if tz_root.exists():
        for zone in sorted(tz_root.glob("thermal_zone*")):
            try:
                ttype = (zone / "type").read_text().strip().lower()
                if any(k in ttype for k in ("x86_pkg", "cpu", "k10", "tctl", "acpitz")):
                    raw = int((zone / "temp").read_text().strip())
                    val = round(raw / 1000.0, 1)
                    if 0 < val < 120:
                        return val
            except Exception:
                continue

    # Method 2: hwmon coretemp/k10temp (Intel/AMD desktop — btop primary path)
    hwmon_root = Path("/sys/class/hwmon")
    if hwmon_root.exists():
        for hwmon in sorted(hwmon_root.iterdir()):
            try:
                name = (hwmon / "name").read_text().strip()
                if name not in ("coretemp", "k10temp", "zenpower"):
                    continue
                for inp in sorted(hwmon.glob("temp*_input")):
                    label_f = inp.with_name(inp.name.replace("_input", "_label"))
                    label   = label_f.read_text().strip().lower() if label_f.exists() else ""
                    if "package" in label or "tctl" in label or not label:
                        raw = int(inp.read_text().strip())
                        val = round(raw / 1000.0, 1)
                        if 0 < val < 120:
                            return val
            except Exception:
                continue
    return None


# ══════════════════════════════════════════════════════════════════════════════
# RAM — /proc/meminfo  (same formula as btop)
# ══════════════════════════════════════════════════════════════════════════════

def _ram():
    """Return (used_mb, total_mb, pct)."""
    fields = {}
    with open("/proc/meminfo") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2:
                fields[parts[0].rstrip(":")] = int(parts[1])   # kB

    total   = fields.get("MemTotal",     0)
    free    = fields.get("MemFree",      0)
    buffers = fields.get("Buffers",      0)
    cached  = fields.get("Cached",       0)
    sreclm  = fields.get("SReclaimable", 0)
    # btop formula: used = total - free - buffers - cached - SReclaimable
    used = max(total - free - buffers - cached - sreclm, 0)
    pct  = round(used / total * 100.0, 1) if total else 0.0
    return int(used // 1024), int(total // 1024), pct


# ══════════════════════════════════════════════════════════════════════════════
# Top CPU processes — /proc/[pid]/stat  (same as btop)
# ══════════════════════════════════════════════════════════════════════════════

class ProcStatProcs:
    """
    Per-process CPU % from /proc/[pid]/stat, normalised to 0–100% of total
    system capacity (sum of all cores), identical to btop's calculation.
    """

    def __init__(self):
        self._cpu_count = self._count_cpus()
        self._hz        = os.sysconf("SC_CLK_TCK")
        self._prev_ts   = time.monotonic()
        self._prev      = self._snapshot()

    @staticmethod
    def _count_cpus() -> int:
        try:
            n = sum(1 for l in open("/proc/stat") if re.match(r"cpu\d", l))
            return n or 1
        except Exception:
            return 1

    @staticmethod
    def _snapshot() -> dict:
        snap = {}
        for pid_dir in Path("/proc").iterdir():
            if not pid_dir.name.isdigit():
                continue
            try:
                stat = (pid_dir / "stat").read_text()
                # comm field is wrapped in parens and may contain spaces
                m = re.match(r"(\d+) \((.+)\) \S+ \S+ \S+ \S+ \S+ \S+ \S+ \S+ \S+ \S+ (\d+) (\d+)", stat)
                if not m:
                    continue
                pid   = int(m.group(1))
                name  = m.group(2)
                ticks = int(m.group(3)) + int(m.group(4))   # utime + stime
                snap[pid] = (name, ticks)
            except Exception:
                pass
        return snap

    def top(self) -> list:
        cur_ts  = time.monotonic()
        cur     = self._snapshot()
        elapsed = cur_ts - self._prev_ts
        total_ticks = elapsed * self._hz * self._cpu_count

        results = []
        for pid, (name, ticks) in cur.items():
            if pid in self._prev:
                delta = ticks - self._prev[pid][1]
                if delta < 0:
                    continue
                pct = round(delta / total_ticks * 100.0, 1) if total_ticks > 0 else 0.0
                results.append({"pid": pid, "name": name, "pct": pct})

        self._prev_ts = cur_ts
        self._prev    = cur
        results.sort(key=lambda x: x["pct"], reverse=True)
        return results[:TOP_N]


# ══════════════════════════════════════════════════════════════════════════════
# GPU — nvidia-smi dmon + pmon  (same streaming source as nvtop)
# ══════════════════════════════════════════════════════════════════════════════

class NvidiaDmon:
    """
    Two background threads:
      dmon -s putvcme  → per-second GPU utilisation + temp + VRAM used
      pmon -s m        → per-process VRAM usage (refreshes every INTERVAL_SEC)

    This is exactly what nvtop reads from the driver via the NVML library;
    nvidia-smi dmon/pmon are the CLI wrappers around the same NVML calls.
    """

    # dmon -s putvcme column layout (0-based, after stripping leading #):
    # 0:gpu  1:pwr  2:gtemp  3:mtemp  4:sm  5:mem  6:enc  7:dec  8:fb  9:bar1  10:rxpci  11:txpci
    DMON_IDX_SM    = 4    # shader (compute) utilisation %
    DMON_IDX_GTEMP = 2    # GPU temperature °C
    DMON_IDX_FB    = 8    # framebuffer (VRAM) used MiB

    def __init__(self):
        self._lock          = threading.Lock()
        self._gpu_data      = {}
        self._procs         = []
        self._alive         = True
        self._vram_total_mb = self._query_vram_total()

        t1 = threading.Thread(target=self._run_dmon, daemon=True, name="dmon")
        t2 = threading.Thread(target=self._run_pmon, daemon=True, name="pmon")
        t1.start()
        t2.start()

    @staticmethod
    def _query_vram_total() -> int:
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5
            )
            return int(r.stdout.strip()) if r.returncode == 0 else 0
        except Exception:
            return 0

    def _run_dmon(self):
        cmd = ["nvidia-smi", "dmon", "-s", "putvcme", "-d", "1"]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True)
            for raw_line in proc.stdout:
                if not self._alive:
                    break
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) <= max(self.DMON_IDX_SM, self.DMON_IDX_GTEMP, self.DMON_IDX_FB):
                    continue
                try:
                    gpu_usage    = float(parts[self.DMON_IDX_SM])
                    gpu_temp     = float(parts[self.DMON_IDX_GTEMP])
                    vram_used_mb = int(parts[self.DMON_IDX_FB])
                    with self._lock:
                        self._gpu_data = {
                            "gpu_usage_pct": round(gpu_usage, 1),
                            "gpu_temp_c":    round(gpu_temp,  1),
                            "vram_used_mb":  vram_used_mb,
                            "vram_total_mb": self._vram_total_mb,
                        }
                except (ValueError, IndexError):
                    pass
            proc.wait()
        except FileNotFoundError:
            logger.info("nvidia-smi not found — GPU metrics will be N/A.")
        except Exception as e:
            logger.warning(f"dmon thread error: {e}")

    def _run_pmon(self):
        """
        nvtop-style: poll every INTERVAL_SEC seconds.
        Discovery: scan /proc/[pid]/fd for open /dev/nvidia[0-9]* handles
                   (catches compute + graphics + display — everything nvtop sees).
        VRAM:      nvidia-smi --query-compute-apps covers CUDA contexts;
                   graphics-only procs show 0 MB (driver-managed, not queryable via CLI).
        """
        while self._alive:
            try:
                self._refresh_procs()
            except Exception as e:
                logger.warning(f"pmon refresh error: {e}")
            for _ in range(INTERVAL_SEC * 4):
                if not self._alive:
                    break
                time.sleep(0.25)

    def _gpu_pids_from_procfs(self) -> set:
        """All PIDs with /dev/nvidia[0-9]* open — same discovery nvtop uses."""
        gpu_pids = set()
        for pid_dir in Path("/proc").iterdir():
            if not pid_dir.name.isdigit():
                continue
            try:
                for fd in (pid_dir / "fd").iterdir():
                    try:
                        if re.match(r"nvidia\d+$", fd.resolve().name):
                            gpu_pids.add(int(pid_dir.name))
                            break
                    except Exception:
                        pass
            except Exception:
                pass
        return gpu_pids

    def _vram_per_pid_smi(self) -> dict:
        """VRAM per PID from nvidia-smi compute-apps query. Returns {pid: mb}."""
        pid_vram = {}
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-compute-apps=pid,used_memory",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5
            )
            if r.returncode == 0:
                for line in r.stdout.strip().splitlines():
                    parts = line.split(",")
                    if len(parts) == 2:
                        try:
                            pid_vram[int(parts[0].strip())] = int(parts[1].strip())
                        except ValueError:
                            pass
        except Exception:
            pass
        return pid_vram

    def _proc_name(self, pid: int) -> str:
        try:
            return Path(f"/proc/{pid}/comm").read_text().strip()
        except Exception:
            return "unknown"

    def _refresh_procs(self):
        gpu_pids   = self._gpu_pids_from_procfs()
        pid_vram   = self._vram_per_pid_smi()
        vram_total = self._vram_total_mb or 1
        procs = []
        for pid in gpu_pids:
            vram_mb = pid_vram.get(pid, 0)
            procs.append({
                "pid":        pid,
                "name":       self._proc_name(pid),
                "gpu_mem_mb": vram_mb,
                "pct":        round(vram_mb / vram_total * 100.0, 1),
            })
        procs.sort(key=lambda x: x["gpu_mem_mb"], reverse=True)
        with self._lock:
            self._procs = procs[:TOP_N]

    def read(self) -> dict:
        with self._lock:
            data  = dict(self._gpu_data)
            procs = list(self._procs)
        data["top_gpu_procs"] = procs
        return data

    def stop(self):
        self._alive = False


# ══════════════════════════════════════════════════════════════════════════════
# History
# ══════════════════════════════════════════════════════════════════════════════

def _append_history(sample: dict):
    with open(HISTORY_FILE, "a") as f:
        f.write(json.dumps(sample) + "\n")
    try:
        with open(HISTORY_FILE) as f:
            lines = f.readlines()
        if len(lines) > HISTORY_MAX:
            with open(HISTORY_FILE, "w") as f:
                f.writelines(lines[-HISTORY_MAX:])
    except Exception as e:
        logger.warning(f"History trim failed: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# Main loop
# ══════════════════════════════════════════════════════════════════════════════

def main():
    logger.info("sysmon_logger started (interval=%ds, top_n=%d, sources=procfs+dmon+pmon)",
                INTERVAL_SEC, TOP_N)

    cpu_stat  = ProcStatCPU()
    proc_stat = ProcStatProcs()
    gpu       = NvidiaDmon()

    # Discard the first CPU samples (delta from boot, not meaningful)
    cpu_stat.percent()
    proc_stat.top()
    time.sleep(1)

    while _running:
        try:
            ts = datetime.utcnow().isoformat(timespec="seconds") + "Z"

            cpu_pct              = cpu_stat.percent()
            cpu_temp             = _cpu_temp()
            ram_used, ram_total, ram_pct = _ram()
            top_cpu              = proc_stat.top()
            gpu_data             = gpu.read()

            sample = {
                "timestamp":     ts,
                "cpu_usage_pct": cpu_pct,
                "cpu_temp_c":    cpu_temp,
                "ram_used_mb":   ram_used,
                "ram_total_mb":  ram_total,
                "ram_pct":       ram_pct,
                "gpu_usage_pct": gpu_data.get("gpu_usage_pct"),
                "gpu_temp_c":    gpu_data.get("gpu_temp_c"),
                "vram_used_mb":  gpu_data.get("vram_used_mb"),
                "vram_total_mb": gpu_data.get("vram_total_mb"),
                "top_cpu_procs": top_cpu,
                "top_gpu_procs": gpu_data.get("top_gpu_procs", []),
            }

            tmp = DATA_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(sample, indent=2))
            tmp.replace(DATA_FILE)
            _append_history(sample)

        except Exception as e:
            logger.error(f"Sample error: {e}", exc_info=True)

        # Sleep in 0.25 s chunks so SIGTERM is handled promptly
        deadline = time.monotonic() + INTERVAL_SEC
        while _running and time.monotonic() < deadline:
            time.sleep(0.25)

    gpu.stop()
    logger.info("sysmon_logger stopped.")


if __name__ == "__main__":
    main()