#!/usr/bin/env python3
"""Gerador de carga para o experimento de concorrência.

Cada processo "worker" faz trabalho CPU-bound previsível (loop aritmético
em float, sem alocação de objetos grandes) e mantém uma região de memória
residente (bytearray tocado periodicamente). Todos os workers são
sincronizados por uma Barrier para começarem exatamente no mesmo instante.

Opcionalmente é iniciada uma "sonda" (probe): um processo leve que executa
uma micro-tarefa repetitiva e registra o tempo de cada iteração. Essa
série é a base da métrica de tempo de resposta.
"""

from __future__ import annotations

import argparse
import csv
import json
import multiprocessing as mp
import os
import time
from pathlib import Path


PROBE_INNER_ITERS = 20_000


def _read_ctxt_switches() -> tuple[int, int]:
    try:
        with open("/proc/self/status") as f:
            vol = invol = 0
            for line in f:
                if line.startswith("voluntary_ctxt_switches:"):
                    vol = int(line.split()[1])
                elif line.startswith("nonvoluntary_ctxt_switches:"):
                    invol = int(line.split()[1])
            return vol, invol
    except OSError:
        return 0, 0


def cpu_memory_worker(worker_id, duration, mem_mb, barrier, result_queue):
    mem = None
    if mem_mb > 0:
        mem = bytearray(mem_mb * 1024 * 1024)
        # Força residência real das páginas (toca a cada 4 KB).
        for i in range(0, len(mem), 4096):
            mem[i] = 1

    barrier.wait()

    start_wall = time.monotonic()
    start_cpu = os.times()
    end = start_wall + duration

    ops = 0
    x = 0.1
    retouch_counter = 0
    while True:
        for _ in range(10_000):
            x = (x * 1.0000001 + 0.9999999) % 1.0e6
        ops += 10_000
        retouch_counter += 1
        # A cada ~100M ops, rescreve algumas páginas para manter o working set quente.
        if mem is not None and retouch_counter >= 10_000:
            retouch_counter = 0
            for i in range(0, len(mem), 65536):
                mem[i] ^= 1
        if time.monotonic() >= end:
            break

    end_wall = time.monotonic()
    end_cpu = os.times()
    vol, invol = _read_ctxt_switches()

    result_queue.put({
        "worker_id": worker_id,
        "pid": os.getpid(),
        "ops": ops,
        "wall_s": end_wall - start_wall,
        "cpu_user_s": end_cpu.user - start_cpu.user,
        "cpu_sys_s": end_cpu.system - start_cpu.system,
        "ctxt_vol": vol,
        "ctxt_invol": invol,
    })


def probe_worker(duration, warmup, barrier, probe_csv_path):
    barrier.wait()
    start = time.monotonic()
    end = start + duration
    warm_end = start + warmup

    samples: list[tuple[float, float]] = []
    x = 0.1
    # Descarta as amostras durante o warmup para não medir o transiente de spin-up.
    while time.monotonic() < warm_end:
        t0 = time.perf_counter()
        for _ in range(PROBE_INNER_ITERS):
            x = x * 1.0000001 + 0.1
        _ = time.perf_counter() - t0

    while time.monotonic() < end:
        wall_ts = time.monotonic()
        t0 = time.perf_counter()
        for _ in range(PROBE_INNER_ITERS):
            x = x * 1.0000001 + 0.1
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        samples.append((wall_ts, elapsed_ms))

    with open(probe_csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp_mono", "latencia_ms"])
        for ts, lat in samples:
            w.writerow([f"{ts:.6f}", f"{lat:.6f}"])


def main():
    parser = argparse.ArgumentParser(description="Workload CPU+memória com sonda de latência.")
    parser.add_argument("--procs", type=int, required=True, help="Número de workers")
    parser.add_argument("--time", type=int, required=True, help="Duração em segundos")
    parser.add_argument("--mem-mb", type=int, default=20, help="MB residentes por worker")
    parser.add_argument("--warmup", type=float, default=3.0, help="Segundos de warmup descartados da sonda")
    parser.add_argument("--probe", action="store_true", help="Inclui a sonda de latência")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    participants = args.procs + (1 if args.probe else 0) + 1  # +1 = processo pai
    barrier = mp.Barrier(participants)
    result_queue: mp.Queue = mp.Queue()

    workers = []
    for i in range(args.procs):
        p = mp.Process(
            target=cpu_memory_worker,
            args=(i, args.time, args.mem_mb, barrier, result_queue),
            name=f"wl-worker-{args.tag}-{i}",
        )
        p.start()
        workers.append(p)

    probe_proc = None
    probe_csv = out_dir / f"probe_{args.tag}.csv"
    if args.probe:
        probe_proc = mp.Process(
            target=probe_worker,
            args=(args.time, args.warmup, barrier, str(probe_csv)),
            name=f"wl-probe-{args.tag}",
        )
        probe_proc.start()

    # Libera a barrier e marca o instante de início para a análise cortar a janela correta.
    start_unix = time.time()
    barrier.wait()

    marker = {
        "tag": args.tag,
        "procs": args.procs,
        "duration": args.time,
        "warmup": args.warmup,
        "mem_mb": args.mem_mb,
        "start_unix": start_unix,
        "expected_end_unix": start_unix + args.time,
        "parent_pid": os.getpid(),
    }
    with open(out_dir / f"marker_{args.tag}.json", "w") as f:
        json.dump(marker, f, indent=2)

    results = [result_queue.get() for _ in workers]
    for w in workers:
        w.join()
    if probe_proc:
        probe_proc.join()

    results.sort(key=lambda r: r["worker_id"])
    with open(out_dir / f"workers_{args.tag}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["worker_id", "pid", "ops", "wall_s", "cpu_user_s",
                    "cpu_sys_s", "ctxt_vol", "ctxt_invol"])
        for r in results:
            w.writerow([r["worker_id"], r["pid"], r["ops"],
                        f"{r['wall_s']:.4f}",
                        f"{r['cpu_user_s']:.4f}",
                        f"{r['cpu_sys_s']:.4f}",
                        r["ctxt_vol"], r["ctxt_invol"]])

    total_ops = sum(r["ops"] for r in results)
    total_wall = max((r["wall_s"] for r in results), default=1.0)
    throughput = total_ops / total_wall if total_wall > 0 else 0.0
    print(f"[{args.tag}] procs={args.procs} ops={total_ops:,} "
          f"throughput={throughput:,.0f} ops/s wall={total_wall:.2f}s")


if __name__ == "__main__":
    main()
