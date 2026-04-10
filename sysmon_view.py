#!/usr/bin/env python3
"""
sysmon_view.py — Live terminal dashboard for sysmon data.
Usage:
  sysmon-view           # show latest snapshot once
  sysmon-view --watch   # refresh every 3 seconds
  sysmon-view --history # show last 20 entries from history
"""

import json
import sys
import time
from pathlib import Path
from datetime import datetime

DATA_FILE    = Path("/var/log/sysmon/sysmon_latest.json")
HISTORY_FILE = Path("/var/log/sysmon/sysmon_history.jsonl")

# viewer is read-only — no logging setup here

# ANSI colors
R  = "\033[0m"
B  = "\033[1m"
CY = "\033[36m"
GR = "\033[32m"
YL = "\033[33m"
RD = "\033[31m"
BL = "\033[34m"
DM = "\033[2m"

def color_pct(v):
    if v is None:        return f"{DM}N/A{R}"
    if v >= 90:          return f"{RD}{B}{v:5.1f}%{R}"
    if v >= 70:          return f"{YL}{v:5.1f}%{R}"
    return               f"{GR}{v:5.1f}%{R}"

def color_temp(v):
    if v is None:        return f"{DM}  N/A{R}"
    if v >= 90:          return f"{RD}{B}{v:4.0f}°C{R}"
    if v >= 70:          return f"{YL}{v:4.0f}°C{R}"
    return               f"{GR}{v:4.0f}°C{R}"

def bar(pct, width=20):
    if pct is None:      return f"[{DM}{'?'*width}{R}]"
    filled = int((pct / 100) * width)
    if pct >= 90:   c = RD
    elif pct >= 70: c = YL
    else:           c = GR
    return f"[{c}{'█'*filled}{DM}{'░'*(width-filled)}{R}]"

def fmt_proc_table(procs, label, pct_key="pct"):
    if not procs:
        return f"  {DM}(no data){R}\n"
    out = ""
    for i, p in enumerate(procs, 1):
        pct = p.get(pct_key, 0)
        name = (p.get("name") or "?")[:22]
        mem = f"  {DM}{p['gpu_mem_mb']}MB{R}" if "gpu_mem_mb" in p else ""
        out += f"  {DM}{i}.{R} {B}{name:<22}{R}  {color_pct(pct)}{mem}\n"
    return out

def color_mem(pct):
    if pct is None:      return f"{DM}N/A{R}"
    if pct >= 90:        return f"{RD}{B}{pct:5.1f}%{R}"
    if pct >= 70:        return f"{YL}{pct:5.1f}%{R}"
    return               f"{GR}{pct:5.1f}%{R}"

def fmt_mem(used_mb, total_mb):
    """Format used/total as e.g.  12.3 / 64.0 GB"""
    if used_mb is None or total_mb is None:
        return f"{DM}N/A{R}"
    def _h(mb):
        if mb >= 1024: return f"{mb/1024:.1f}GB"
        return f"{mb}MB"
    pct = used_mb / total_mb * 100 if total_mb else 0
    col = RD+B if pct >= 90 else (YL if pct >= 70 else GR)
    return f"{col}{_h(used_mb)}{R}{DM}/{_h(total_mb)}{R}"

def render(data: dict):
    ts = data.get("timestamp", "?")
    try:
        dt = datetime.fromisoformat(ts.replace("Z",""))
        ts_fmt = dt.strftime("%Y-%m-%d  %H:%M:%S UTC")
    except Exception:
        ts_fmt = ts

    cpu_u = data.get("cpu_usage_pct")
    cpu_t = data.get("cpu_temp_c")
    ram_u = data.get("ram_used_mb")
    ram_t = data.get("ram_total_mb")
    ram_p = data.get("ram_pct")
    gpu_u = data.get("gpu_usage_pct")
    gpu_t = data.get("gpu_temp_c")
    vr_u  = data.get("vram_used_mb")
    vr_t  = data.get("vram_total_mb")

    vram_pct = round(vr_u / vr_t * 100, 1) if vr_u is not None and vr_t else None

    lines = [
        f"\n{B}{CY}╔══ System Monitor ═══════════════════════════════════╗{R}",
        f"{B}{CY}║{R}  {DM}{ts_fmt}{R}",
        f"{B}{CY}╠══ CPU ══════════════════════════════════════════════╣{R}",
        f"{B}{CY}║{R}  Usage   {color_pct(cpu_u)}  {bar(cpu_u)}",
        f"{B}{CY}║{R}  Temp    {color_temp(cpu_t)}",
        f"{B}{CY}╠══ RAM ══════════════════════════════════════════════╣{R}",
        f"{B}{CY}║{R}  Usage   {color_mem(ram_p)}  {bar(ram_p)}",
        f"{B}{CY}║{R}  Memory  {fmt_mem(ram_u, ram_t)}",
        f"{B}{CY}╠══ GPU ══════════════════════════════════════════════╣{R}",
        f"{B}{CY}║{R}  Usage   {color_pct(gpu_u)}  {bar(gpu_u)}",
        f"{B}{CY}║{R}  Temp    {color_temp(gpu_t)}",
        f"{B}{CY}╠══ VRAM ═════════════════════════════════════════════╣{R}",
        f"{B}{CY}║{R}  Usage   {color_mem(vram_pct)}  {bar(vram_pct)}",
        f"{B}{CY}║{R}  Memory  {fmt_mem(vr_u, vr_t)}",
        f"{B}{CY}╠══ Top {len(data.get('top_cpu_procs',[]))} CPU Processes ═══════════════════════════╣{R}",
    ]

    for line in fmt_proc_table(data.get("top_cpu_procs", []), "CPU").splitlines():
        lines.append(f"{B}{CY}║{R} {line}")

    lines.append(f"{B}{CY}╠══ Top {len(data.get('top_gpu_procs',[]))} GPU Processes (VRAM) ══════════════════════╣{R}")

    for line in fmt_proc_table(data.get("top_gpu_procs", []), "GPU").splitlines():
        lines.append(f"{B}{CY}║{R} {line}")

    lines.append(f"{B}{CY}╚═════════════════════════════════════════════════════╝{R}")
    return "\n".join(lines)


def show_history(n=20):
    if not HISTORY_FILE.exists():
        print(f"{RD}History file not found: {HISTORY_FILE}{R}")
        return
    with open(HISTORY_FILE) as f:
        lines = f.readlines()
    entries = lines[-n:]
    print(f"\n{B}Last {len(entries)} entries:{R}\n")
    header = f"{'Timestamp':<22} {'CPU%':>6} {'CPU°C':>6} {'RAM%':>6} {'GPU%':>6} {'GPU°C':>6} {'VRAM%':>6}"
    print(f"{B}{header}{R}")
    print("─" * len(header))
    for line in entries:
        try:
            d = json.loads(line)
            def _f(key): return d.get(key)
            cu  = _f("cpu_usage_pct"); ct = _f("cpu_temp_c")
            rp  = _f("ram_pct")
            gu  = _f("gpu_usage_pct"); gt = _f("gpu_temp_c")
            vru = _f("vram_used_mb");  vrt = _f("vram_total_mb")
            vp  = round(vru/vrt*100,1) if vru is not None and vrt else None
            ts  = d.get("timestamp","?")[:19]
            print(
                f"{DM}{ts}{R}  "
                f"{color_pct(cu)} {color_temp(ct)} "
                f"{color_pct(rp)} "
                f"{color_pct(gu)} {color_temp(gt)} "
                f"{color_pct(vp)}"
            )
        except Exception:
            pass


def main():
    watch   = "--watch"   in sys.argv
    history = "--history" in sys.argv

    if history:
        show_history()
        return

    if not DATA_FILE.exists():
        print(f"{RD}Data file not found: {DATA_FILE}{R}")
        print(f"{YL}Is the sysmon service running?  →  sudo systemctl status sysmon{R}")
        return

    if watch:
        try:
            while True:
                data = json.loads(DATA_FILE.read_text())
                # Clear screen
                print("\033[2J\033[H", end="")
                print(render(data))
                print(f"\n{DM}Press Ctrl+C to exit — refreshing every 3s{R}")
                time.sleep(3)
        except KeyboardInterrupt:
            print(f"\n{DM}Stopped.{R}")
    else:
        data = json.loads(DATA_FILE.read_text())
        print(render(data))


if __name__ == "__main__":
    main()