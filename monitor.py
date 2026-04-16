#!/usr/bin/env python3
"""Monitor de métricas do sistema em intervalos precisos.

Amostra diretamente o /proc em cada tick (sem forks para `vmstat`, `ps`
ou `free`) e grava um CSV com:
  - divisão de CPU (user/sys/iowait/idle/steal) calculada por diferença
    das contagens cumulativas em /proc/stat;
  - pressão de escalonamento (procs_running, load1, context switches/s);
  - memória (used, available, swap) vinda de /proc/meminfo;
  - page faults de /proc/vmstat;
  - PSI de /proc/pressure/{cpu,memory,io} se disponível.

O loop usa time.monotonic() com compensação de drift para manter o
intervalo estável mesmo sob carga pesada.
"""

from __future__ import annotations

import argparse
import csv
import os
import signal
import sys
import time
from typing import Optional


CPU_FIELDS = ["user", "nice", "sys", "idle", "iowait", "irq",
              "softirq", "steal", "guest", "guest_nice"]


def read_stat() -> dict:
    out: dict = {}
    with open("/proc/stat") as f:
        for line in f:
            if line.startswith("cpu "):
                parts = line.split()
                out["cpu"] = list(map(int, parts[1:]))
            elif line.startswith("ctxt "):
                out["ctxt"] = int(line.split()[1])
            elif line.startswith("intr "):
                out["intr"] = int(line.split()[1])
            elif line.startswith("procs_running"):
                out["procs_running"] = int(line.split()[1])
            elif line.startswith("procs_blocked"):
                out["procs_blocked"] = int(line.split()[1])
    return out


def read_meminfo() -> dict:
    d = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            d[k] = int(v.strip().split()[0])  # kB
    return d


def read_loadavg() -> tuple[float, float, float]:
    with open("/proc/loadavg") as f:
        parts = f.read().split()
    return float(parts[0]), float(parts[1]), float(parts[2])


def read_vmstat() -> dict:
    d = {}
    with open("/proc/vmstat") as f:
        for line in f:
            k, v = line.split()
            d[k] = int(v)
    return d


def read_pressure(resource: str) -> Optional[float]:
    path = f"/proc/pressure/{resource}"
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("some "):
                    kv = dict(tok.split("=") for tok in line.split()[1:])
                    return float(kv.get("avg10", 0.0))
    except OSError:
        return None
    return None


def cpu_deltas(prev: list[int], cur: list[int]) -> dict[str, float]:
    diff = [cur[i] - prev[i] for i in range(len(prev))]
    total = sum(diff)
    if total <= 0:
        return {k: 0.0 for k in CPU_FIELDS[:8]}
    return {k: 100.0 * diff[i] / total for i, k in enumerate(CPU_FIELDS[:len(diff)])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()

    fields = [
        "timestamp_unix", "timestamp_mono",
        "load1", "procs_running", "procs_blocked",
        "cpu_usr", "cpu_sys", "cpu_iowait", "cpu_idle", "cpu_steal",
        "ctxt_per_s", "intr_per_s",
        "mem_used_mb", "mem_available_mb", "swap_used_mb",
        "pgfault_per_s", "pgmajfault_per_s",
        "psi_cpu_avg10", "psi_mem_avg10", "psi_io_avg10",
    ]

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    out_f = open(args.out, "w", newline="")
    writer = csv.writer(out_f)
    writer.writerow(fields)
    out_f.flush()

    prev_stat = read_stat()
    prev_vm = read_vmstat()
    prev_mono = time.monotonic()
    next_tick = prev_mono + args.interval

    try:
        while running:
            now = time.monotonic()
            if now < next_tick:
                time.sleep(min(next_tick - now, 0.5))
                continue

            cur_stat = read_stat()
            cur_vm = read_vmstat()
            cur_mono = time.monotonic()
            dt = cur_mono - prev_mono
            if dt <= 0:
                dt = args.interval

            cpu = cpu_deltas(prev_stat["cpu"], cur_stat["cpu"])
            ctxt_s = (cur_stat["ctxt"] - prev_stat["ctxt"]) / dt
            intr_s = (cur_stat["intr"] - prev_stat["intr"]) / dt
            pgfault_s = (cur_vm.get("pgfault", 0) - prev_vm.get("pgfault", 0)) / dt
            pgmajf_s = (cur_vm.get("pgmajfault", 0) - prev_vm.get("pgmajfault", 0)) / dt

            mi = read_meminfo()
            load1, _, _ = read_loadavg()
            mem_used_mb = (mi["MemTotal"] - mi["MemAvailable"]) // 1024
            mem_avail_mb = mi["MemAvailable"] // 1024
            swap_used_mb = (mi.get("SwapTotal", 0) - mi.get("SwapFree", 0)) // 1024

            psi_cpu = read_pressure("cpu") or 0.0
            psi_mem = read_pressure("memory") or 0.0
            psi_io = read_pressure("io") or 0.0

            writer.writerow([
                f"{time.time():.3f}",
                f"{cur_mono:.3f}",
                f"{load1:.2f}",
                cur_stat["procs_running"],
                cur_stat["procs_blocked"],
                f"{cpu['user']:.2f}",
                f"{cpu['sys']:.2f}",
                f"{cpu['iowait']:.2f}",
                f"{cpu['idle']:.2f}",
                f"{cpu.get('steal', 0.0):.2f}",
                f"{ctxt_s:.1f}",
                f"{intr_s:.1f}",
                mem_used_mb,
                mem_avail_mb,
                swap_used_mb,
                f"{pgfault_s:.1f}",
                f"{pgmajf_s:.2f}",
                f"{psi_cpu:.2f}",
                f"{psi_mem:.2f}",
                f"{psi_io:.2f}",
            ])
            out_f.flush()

            prev_stat = cur_stat
            prev_vm = cur_vm
            prev_mono = cur_mono
            # Agenda o próximo tick pelo relógio absoluto: evita drift acumulado.
            next_tick += args.interval
            # Se ficamos muito atrasados, realinha no tick atual para não disparar em rajada.
            if next_tick < cur_mono:
                next_tick = cur_mono + args.interval
    finally:
        out_f.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
