#!/usr/bin/env python3
"""Analisa os resultados do experimento e gera gráficos + relatório.

Para cada cenário × repetição:
  - lê o marker_*.json (instante de início e fim da carga)
  - recorta a janela estável do monitor (descarta warmup/cooldown)
  - agrega probe (latência) e workers (throughput, trocas de contexto)

Saídas em <dir>:
  - tabela.csv
  - grafico_cpu.png, grafico_scheduler.png, grafico_memoria.png,
    grafico_pressao.png, grafico_latencia_sonda.png, grafico_throughput.png
  - relatorio.md
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from statistics import mean, pstdev

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    HAS_PLOT = True
except ImportError:
    HAS_PLOT = False
    plt = None  # type: ignore
    np = None  # type: ignore


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def stats(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    if len(values) == 1:
        return float(values[0]), 0.0
    return float(mean(values)), float(pstdev(values))


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    if HAS_PLOT:
        return float(np.percentile(values, p))
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    frac = k - lo
    return s[lo] + (s[hi] - s[lo]) * frac


def aggregate_monitor_window(rows: list[dict], t_start: float, t_end: float) -> dict:
    numeric_cols = [
        "load1", "procs_running", "procs_blocked",
        "cpu_usr", "cpu_sys", "cpu_iowait", "cpu_idle", "cpu_steal",
        "ctxt_per_s", "intr_per_s",
        "mem_used_mb", "mem_available_mb", "swap_used_mb",
        "pgfault_per_s", "pgmajfault_per_s",
        "psi_cpu_avg10", "psi_mem_avg10", "psi_io_avg10",
    ]
    collected = {c: [] for c in numeric_cols}
    for r in rows:
        ts = float(r["timestamp_unix"])
        if t_start <= ts <= t_end:
            for c in numeric_cols:
                try:
                    collected[c].append(float(r[c]))
                except (KeyError, ValueError):
                    pass
    return {c: stats(v) for c, v in collected.items()}


def plot_grouped(results, x_key, series, title, ylabel, out_path, logx=True):
    if not HAS_PLOT:
        return
    plt.figure(figsize=(9, 5.5))
    x = [r[x_key] for r in results]
    for label, key in series:
        y = [r[key][0] for r in results]
        yerr = [r[key][1] for r in results]
        plt.errorbar(x, y, yerr=yerr, marker="o", capsize=3, label=label, linewidth=1.8)
    if logx:
        plt.xscale("log", base=2)
    plt.xticks(x, [str(v) for v in x])
    plt.xlabel("Processos simultâneos")
    plt.ylabel(ylabel)
    plt.title(title)
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close()


def analyze(out_dir: Path) -> None:
    with open(out_dir / "config.json") as f:
        cfg = json.load(f)

    scenarios: list[int] = cfg["scenarios"]
    reps: int = cfg["reps"]
    warmup: float = cfg["warmup"]

    # Baseline
    baseline_rows = read_rows(out_dir / "monitor_baseline.csv")
    if baseline_rows:
        ts = [float(r["timestamp_unix"]) for r in baseline_rows]
        bt0, bt1 = ts[0], ts[-1]
        baseline_agg = aggregate_monitor_window(baseline_rows, bt0, bt1)
    else:
        baseline_agg = {}

    results: list[dict] = []

    for procs in scenarios:
        probe_lats_all: list[float] = []
        agg_runs: list[dict] = []
        throughputs: list[float] = []
        ctxt_invol_per_worker: list[float] = []

        for rep in range(1, reps + 1):
            tag = f"p{procs}_r{rep}"
            marker_p = out_dir / f"marker_{tag}.json"
            monitor_p = out_dir / f"monitor_{tag}.csv"
            probe_p = out_dir / f"probe_{tag}.csv"
            workers_p = out_dir / f"workers_{tag}.csv"

            if not marker_p.exists():
                continue
            with open(marker_p) as f:
                marker = json.load(f)
            t_start = marker["start_unix"] + warmup
            t_end = marker["expected_end_unix"]

            mon_rows = read_rows(monitor_p)
            if mon_rows:
                agg_runs.append(aggregate_monitor_window(mon_rows, t_start, t_end))

            probe_rows = read_rows(probe_p)
            probe_lats_all.extend(float(r["latencia_ms"]) for r in probe_rows)

            wrows = read_rows(workers_p)
            if wrows:
                total_ops = sum(int(r["ops"]) for r in wrows)
                wall = max(float(r["wall_s"]) for r in wrows)
                if wall > 0:
                    throughputs.append(total_ops / wall)
                ctxt_invol_per_worker.extend(
                    int(r["ctxt_invol"]) / float(r["wall_s"])
                    for r in wrows if float(r["wall_s"]) > 0
                )

        # Combina as repetições: média das médias.
        def combine(key):
            vals = [agg[key][0] for agg in agg_runs if key in agg]
            return stats(vals)

        metrics = {}
        if agg_runs:
            for key in agg_runs[0].keys():
                metrics[key] = combine(key)

        thr_mean, thr_std = stats(throughputs)
        ctxt_invol_mean, _ = stats(ctxt_invol_per_worker)

        results.append({
            "procs": procs,
            "reps_ok": len(agg_runs),
            "probe_n": len(probe_lats_all),
            "probe_mean_ms": mean(probe_lats_all) if probe_lats_all else 0.0,
            "probe_p50_ms": percentile(probe_lats_all, 50),
            "probe_p95_ms": percentile(probe_lats_all, 95),
            "probe_p99_ms": percentile(probe_lats_all, 99),
            "throughput_ops_s": (thr_mean, thr_std),
            "ctxt_invol_per_worker_s": (ctxt_invol_mean, 0.0),
            **metrics,
        })

    # ----- CSV tabular -----
    tabela_path = out_dir / "tabela.csv"
    with open(tabela_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "procs", "reps_ok",
            "cpu_usr_mean", "cpu_usr_std",
            "cpu_sys_mean", "cpu_sys_std",
            "cpu_iowait_mean", "cpu_idle_mean",
            "load1_mean", "runq_mean",
            "ctxt_s_mean", "ctxt_s_std",
            "mem_used_mb_mean", "mem_available_mb_mean",
            "swap_used_mb_mean", "pgmajfault_s_mean",
            "psi_cpu_mean", "psi_mem_mean",
            "probe_p50_ms", "probe_p95_ms", "probe_p99_ms",
            "throughput_ops_s_mean", "throughput_ops_s_std",
        ])
        for r in results:
            def m(k): return r.get(k, (0.0, 0.0))
            w.writerow([
                r["procs"], r["reps_ok"],
                f"{m('cpu_usr')[0]:.2f}", f"{m('cpu_usr')[1]:.2f}",
                f"{m('cpu_sys')[0]:.2f}", f"{m('cpu_sys')[1]:.2f}",
                f"{m('cpu_iowait')[0]:.2f}", f"{m('cpu_idle')[0]:.2f}",
                f"{m('load1')[0]:.2f}", f"{m('procs_running')[0]:.2f}",
                f"{m('ctxt_per_s')[0]:.1f}", f"{m('ctxt_per_s')[1]:.1f}",
                f"{m('mem_used_mb')[0]:.0f}", f"{m('mem_available_mb')[0]:.0f}",
                f"{m('swap_used_mb')[0]:.0f}", f"{m('pgmajfault_per_s')[0]:.2f}",
                f"{m('psi_cpu_avg10')[0]:.2f}", f"{m('psi_mem_avg10')[0]:.2f}",
                f"{r['probe_p50_ms']:.3f}", f"{r['probe_p95_ms']:.3f}", f"{r['probe_p99_ms']:.3f}",
                f"{r['throughput_ops_s'][0]:.0f}", f"{r['throughput_ops_s'][1]:.0f}",
            ])

    # ----- Gráficos -----
    plot_grouped(
        results, "procs",
        [("%user", "cpu_usr"), ("%sys", "cpu_sys"),
         ("%iowait", "cpu_iowait"), ("%idle", "cpu_idle")],
        "Uso de CPU vs. Concorrência", "% CPU",
        out_dir / "grafico_cpu.png",
    )
    plot_grouped(
        results, "procs",
        [("Context switches/s", "ctxt_per_s")],
        "Context switches vs. Concorrência", "trocas / s",
        out_dir / "grafico_scheduler.png",
    )
    plot_grouped(
        results, "procs",
        [("Run queue (procs_running)", "procs_running"), ("Load1", "load1")],
        "Pressão no escalonador", "valor",
        out_dir / "grafico_runqueue.png",
    )
    plot_grouped(
        results, "procs",
        [("Memória usada (MB)", "mem_used_mb"),
         ("Memória disponível (MB)", "mem_available_mb")],
        "Memória vs. Concorrência", "MB",
        out_dir / "grafico_memoria.png",
    )
    plot_grouped(
        results, "procs",
        [("major faults/s", "pgmajfault_per_s"),
         ("PSI memory avg10", "psi_mem_avg10"),
         ("PSI cpu avg10", "psi_cpu_avg10")],
        "Pressão do sistema", "valor",
        out_dir / "grafico_pressao.png",
    )

    if HAS_PLOT:
        x = [r["procs"] for r in results]

        plt.figure(figsize=(9, 5.5))
        plt.plot(x, [r["probe_p50_ms"] for r in results], marker="o", label="p50")
        plt.plot(x, [r["probe_p95_ms"] for r in results], marker="s", label="p95")
        plt.plot(x, [r["probe_p99_ms"] for r in results], marker="^", label="p99")
        plt.xscale("log", base=2)
        plt.xticks(x, [str(v) for v in x])
        plt.xlabel("Processos simultâneos")
        plt.ylabel("Latência da sonda (ms)")
        plt.title("Tempo de resposta da tarefa-sonda vs. Concorrência")
        plt.grid(True, alpha=0.3)
        plt.legend()
        plt.tight_layout()
        plt.savefig(out_dir / "grafico_latencia_sonda.png", dpi=150)
        plt.close()

        plt.figure(figsize=(9, 5.5))
        y = [r["throughput_ops_s"][0] / 1e6 for r in results]
        yerr = [r["throughput_ops_s"][1] / 1e6 for r in results]
        plt.errorbar(x, y, yerr=yerr, marker="o", capsize=3, linewidth=1.8)
        plt.xscale("log", base=2)
        plt.xticks(x, [str(v) for v in x])
        plt.xlabel("Processos simultâneos")
        plt.ylabel("Throughput agregado (M ops/s)")
        plt.title("Throughput total vs. Concorrência")
        plt.grid(True, alpha=0.3)
        plt.tight_layout()
        plt.savefig(out_dir / "grafico_throughput.png", dpi=150)
        plt.close()

    # ----- Relatório Markdown -----
    lines: list[str] = []
    lines.append("# Relatório do experimento — Impacto da concorrência no desempenho\n")
    lines.append("## Configuração\n")
    lines.append(f"- Preset: `{cfg.get('preset', 'custom')}`")
    lines.append(f"- Duração por rodada: **{cfg['duration']} s**")
    lines.append(f"- Repetições por cenário: **{reps}**")
    lines.append(f"- Cenários: **{scenarios}**")
    lines.append(f"- Warmup (descartado): {cfg['warmup']} s | Cooldown: {cfg['cooldown']} s")
    lines.append(f"- RAM residente por worker: {cfg['mem_mb']} MB")
    lines.append(f"- Hardware: **{cfg['nproc']} CPUs**, **{cfg['total_mem_mb']} MB RAM**")
    lines.append(f"- Início: {cfg.get('started_at', '?')}\n")

    if baseline_agg:
        lines.append("## Baseline (sistema ocioso)\n")
        lines.append(f"- %user: {baseline_agg['cpu_usr'][0]:.2f}  "
                     f"%sys: {baseline_agg['cpu_sys'][0]:.2f}  "
                     f"%idle: {baseline_agg['cpu_idle'][0]:.2f}")
        lines.append(f"- context switches/s: {baseline_agg['ctxt_per_s'][0]:.0f}")
        lines.append(f"- mem disponível: {baseline_agg['mem_available_mb'][0]:.0f} MB")
        lines.append(f"- load1: {baseline_agg['load1'][0]:.2f}\n")

    lines.append("## Tabela comparativa\n")
    lines.append("_Valores = média ± desvio-padrão populacional ao longo das repetições e da janela estável (pós-warmup)._\n")
    lines.append("| Procs | %user | %sys | %iowait | %idle | ctxt/s | runq | Load1 | Mem usada (MB) | major flts/s | PSI mem | Sonda p50 (ms) | Sonda p95 (ms) | Sonda p99 (ms) | Throughput (Mops/s) |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in results:
        def fmt(k):
            v = r.get(k, (0.0, 0.0))
            return f"{v[0]:.2f}±{v[1]:.2f}"
        thr = r["throughput_ops_s"]
        lines.append(
            f"| {r['procs']} "
            f"| {fmt('cpu_usr')} | {fmt('cpu_sys')} | {fmt('cpu_iowait')} | {fmt('cpu_idle')} "
            f"| {fmt('ctxt_per_s')} | {fmt('procs_running')} | {fmt('load1')} "
            f"| {fmt('mem_used_mb')} | {fmt('pgmajfault_per_s')} | {fmt('psi_mem_avg10')} "
            f"| {r['probe_p50_ms']:.2f} | {r['probe_p95_ms']:.2f} | {r['probe_p99_ms']:.2f} "
            f"| {thr[0]/1e6:.2f}±{thr[1]/1e6:.2f} |"
        )

    if HAS_PLOT:
        lines.append("\n## Gráficos\n")
        for g in [
            "grafico_cpu.png",
            "grafico_scheduler.png",
            "grafico_runqueue.png",
            "grafico_memoria.png",
            "grafico_pressao.png",
            "grafico_latencia_sonda.png",
            "grafico_throughput.png",
        ]:
            lines.append(f"![{g}]({g})\n")
    else:
        lines.append("\n> _Gráficos não gerados: instale `matplotlib` e `numpy` "
                     "(`pip install -r requirements.txt`) e rode novamente._\n")

    lines.append("## Interpretação (ligação com o referencial teórico)\n")
    lines.append(
        f"- **Região de subcarga** (procs ≤ {cfg['nproc']}): espera-se `%idle` alto, "
        "runqueue ≈ número de procs ativos, latência da sonda estável próxima ao baseline. "
        "O escalonador acomoda todas as tarefas sem preempção forçada."
    )
    lines.append(
        f"- **Saturação** (procs ≈ {cfg['nproc']}): `%user` aproxima 100%, `%idle` tende a zero, "
        "runqueue cresce, e a latência da sonda começa a subir linearmente em N "
        "(consistente com a fórmula de Little para fila M/M/c com serviço FIFO e time-slicing)."
    )
    lines.append(
        "- **Sobrecarga** (procs ≫ CPUs): `context switches/s` e `%sys` sobem pelo custo "
        "de chaveamento de contexto (salvamento de registradores, TLB flush, invalidação de cache). "
        "Esse custo aparece como overhead puro — o throughput agregado estabiliza ou cai "
        "apesar de haver mais processos, caracterizando a **curva de joelho** prevista pela lei de Amdahl "
        "e pelos modelos de escalonamento preemptivo."
    )
    lines.append(
        "- **Pressão de memória**: se `major faults/s` ou `PSI memory avg10` crescem, o "
        "working set dos processos excede a RAM e o kernel começa a recuperar páginas agressivamente. "
        "Em sistemas com swap, isso desencadeia *thrashing*; sem swap, o OOM killer pode atuar. "
        "É o ponto onde o throughput colapsa mesmo que a CPU ainda pareça disponível."
    )
    lines.append(
        "- **Tempo de resposta** (sonda): os percentis **p95/p99** capturam a *tail latency* "
        "— efeito mais sentido pelo usuário do que a média. Sob concorrência alta, a variabilidade "
        "aumenta mais rápido que a média, o que é o assinatura clássica de escalonamento round-robin "
        "sob contenção."
    )

    with open(out_dir / "relatorio.md", "w") as f:
        f.write("\n".join(lines))

    print(f"Gerado em {out_dir}:")
    print("  - tabela.csv")
    if HAS_PLOT:
        print("  - grafico_*.png")
    else:
        print("  - (gráficos omitidos: instale matplotlib e numpy — ver requirements.txt)")
    print("  - relatorio.md")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dir", required=True, help="Pasta de resultados gerada pelo orquestrador")
    args = p.parse_args()
    analyze(Path(args.dir))


if __name__ == "__main__":
    main()
