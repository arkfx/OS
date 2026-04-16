#!/usr/bin/env bash
# Orquestrador do experimento "Impacto da concorrência no desempenho".
#
# Fluxo:
#   1) Coleta baseline (sistema ocioso)
#   2) Para cada cenário (N processos) × repetições:
#         - inicia monitor.py em background
#         - executa workload.py (com barrier interna e sonda de latência)
#         - encerra o monitor
#         - cooldown
#   3) Deixa tudo pronto para `python3 analise.py --dir <saida>`
#
# Uso:
#   ./orquestrador.sh                 # menu interativo
#   ./orquestrador.sh --preset rapido
#   ./orquestrador.sh --preset medio
#   ./orquestrador.sh --preset robusto
#   ./orquestrador.sh --duracao 20 --reps 2 --cenarios "1 4 8 16 32 64"

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PRESET=""
DURATION=""
REPS=""
SCENARIOS=""
MEM_MB=""
OUT_DIR=""
YES=0

usage() {
    cat <<EOF
Uso: $0 [opções]
  --preset rapido|medio|robusto   Preset pronto
  --duracao N                      Segundos de carga por rodada
  --reps N                         Repetições por cenário
  --cenarios "1 4 8 16"            Lista de cenários (nº de processos)
  --mem-mb N                       MB residentes por worker (default 20)
  --out-dir DIR                    Pasta de saída
  --yes                            Não pede confirmação
  -h, --help                       Esta ajuda

Sem argumentos, abre menu interativo.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --preset)   PRESET="$2"; shift 2;;
        --duracao)  DURATION="$2"; shift 2;;
        --reps)     REPS="$2"; shift 2;;
        --cenarios) SCENARIOS="$2"; shift 2;;
        --mem-mb)   MEM_MB="$2"; shift 2;;
        --out-dir)  OUT_DIR="$2"; shift 2;;
        --yes)      YES=1; shift;;
        -h|--help)  usage; exit 0;;
        *) echo "Argumento desconhecido: $1" >&2; usage; exit 1;;
    esac
done

# ----- Menu interativo -----
if [[ -z "$PRESET" && -z "$DURATION" && -z "$REPS" && -z "$SCENARIOS" ]]; then
    echo "================================================================"
    echo "  Experimento: impacto da concorrência no desempenho do sistema"
    echo "================================================================"
    echo
    echo "Escolha um preset:"
    echo "  1) rápido    :  15s × 1 rep  × [1, 4, 8, 16, 32]        (~4 min  - ideal para apresentar em aula)"
    echo "  2) médio     :  20s × 2 reps × [1, 4, 8, 16, 32, 64]    (~12 min - números mais confiáveis)"
    echo "  3) robusto   :  30s × 3 reps × [1, 4, 8, 16, 32, 64]    (~25 min - dados para o relatório final)"
    echo "  4) custom    :  eu defino os parâmetros"
    echo
    read -r -p "Opção [1-4, padrão=1]: " choice
    choice=${choice:-1}
    case "$choice" in
        1) PRESET=rapido ;;
        2) PRESET=medio ;;
        3) PRESET=robusto ;;
        4)
            read -r -p "Duração por rodada em segundos [20]: " DURATION
            DURATION=${DURATION:-20}
            read -r -p "Repetições por cenário [2]: " REPS
            REPS=${REPS:-2}
            read -r -p "Cenários (nº procs, separados por espaço) [1 4 8 16 32 64]: " SCENARIOS
            SCENARIOS=${SCENARIOS:-"1 4 8 16 32 64"}
            ;;
        *) echo "Opção inválida."; exit 1 ;;
    esac
fi

# ----- Aplica preset -----
case "${PRESET:-}" in
    rapido)
        DURATION=${DURATION:-15}
        REPS=${REPS:-1}
        SCENARIOS=${SCENARIOS:-"1 4 8 16 32"}
        ;;
    medio)
        DURATION=${DURATION:-20}
        REPS=${REPS:-2}
        SCENARIOS=${SCENARIOS:-"1 4 8 16 32 64"}
        ;;
    robusto)
        DURATION=${DURATION:-30}
        REPS=${REPS:-3}
        SCENARIOS=${SCENARIOS:-"1 4 8 16 32 64"}
        ;;
    "")
        : # valores custom vindos da CLI
        ;;
    *) echo "Preset desconhecido: $PRESET" >&2; exit 1 ;;
esac

MEM_MB=${MEM_MB:-20}
OUT_DIR=${OUT_DIR:-"resultados_$(date +%Y%m%d_%H%M%S)"}
WARMUP=3
COOLDOWN=5
BASELINE=20

# ----- Estimativa de tempo -----
IFS=' ' read -r -a SC_ARR <<< "$SCENARIOS"
N_SC=${#SC_ARR[@]}
RUNS=$(( N_SC * REPS ))
PER_RUN=$(( DURATION + COOLDOWN + 2 ))     # +2s de margem (start monitor + join)
TOTAL_S=$(( BASELINE + RUNS * PER_RUN ))

NPROC=$(nproc)
TOTAL_MEM_MB=$(free -m | awk '/^Mem:/ {print $2}')
MAX_CONCURRENT_MEM_MB=$(( $(printf '%s\n' "${SC_ARR[@]}" | sort -n | tail -1) * MEM_MB ))

echo
echo "================================================================"
echo "  Parâmetros do experimento"
echo "================================================================"
printf "  Cenários         : %s\n" "$SCENARIOS"
printf "  Repetições       : %s\n" "$REPS"
printf "  Duração/rodada   : %ss\n" "$DURATION"
printf "  Warmup (sonda)   : %ss       Cooldown entre rodadas: %ss\n" "$WARMUP" "$COOLDOWN"
printf "  Baseline ocioso  : %ss\n" "$BASELINE"
printf "  RAM por worker   : %s MB    (pior caso concorrente: %s MB em %s MB totais)\n" \
       "$MEM_MB" "$MAX_CONCURRENT_MEM_MB" "$TOTAL_MEM_MB"
printf "  CPUs disponíveis : %s\n" "$NPROC"
printf "  Diretório        : %s\n" "$OUT_DIR"
printf "  Tempo estimado   : ~%ss  (~%s min)\n" "$TOTAL_S" "$(( (TOTAL_S + 59) / 60 ))"
echo "================================================================"

if (( MAX_CONCURRENT_MEM_MB > TOTAL_MEM_MB * 80 / 100 )); then
    echo
    echo "  !! AVISO: o pior cenário aloca ${MAX_CONCURRENT_MEM_MB} MB, acima de 80% da RAM."
    echo "            Pode haver swap/OOM. Considere reduzir --mem-mb ou os cenários."
fi

if (( YES == 0 )); then
    echo
    read -r -p "Prosseguir? [S/n] " ans
    ans=${ans:-S}
    if [[ "$ans" =~ ^[Nn]$ ]]; then
        echo "Cancelado."
        exit 0
    fi
fi

mkdir -p "$OUT_DIR"

# Dump da configuração (o analise.py lê daqui).
cat > "$OUT_DIR/config.json" <<EOF
{
  "preset": "${PRESET:-custom}",
  "duration": $DURATION,
  "reps": $REPS,
  "scenarios": [$(echo "$SCENARIOS" | tr -s ' ' | sed 's/^ //;s/ $//;s/ /, /g')],
  "warmup": $WARMUP,
  "cooldown": $COOLDOWN,
  "baseline": $BASELINE,
  "mem_mb": $MEM_MB,
  "nproc": $NPROC,
  "total_mem_mb": $TOTAL_MEM_MB,
  "started_at": "$(date -Iseconds)"
}
EOF

MONITOR_PID=""

start_monitor() {
    local tag="$1"
    python3 monitor.py --out "$OUT_DIR/monitor_${tag}.csv" --interval 1.0 &
    MONITOR_PID=$!
}

stop_monitor() {
    if [[ -n "$MONITOR_PID" ]] && kill -0 "$MONITOR_PID" 2>/dev/null; then
        kill -TERM "$MONITOR_PID" 2>/dev/null || true
        wait "$MONITOR_PID" 2>/dev/null || true
    fi
    MONITOR_PID=""
}

# Garante limpeza em Ctrl-C
cleanup() {
    stop_monitor
}
trap cleanup EXIT INT TERM

echo
echo "[*] Coletando baseline (sistema ocioso) por ${BASELINE}s..."
start_monitor baseline
sleep "$BASELINE"
stop_monitor
echo "[+] Baseline salvo em monitor_baseline.csv"

RUN_IDX=0
for PROCS in $SCENARIOS; do
    for REP in $(seq 1 "$REPS"); do
        RUN_IDX=$((RUN_IDX + 1))
        TAG="p${PROCS}_r${REP}"
        echo
        echo "--- [${RUN_IDX}/${RUNS}] Cenário: ${PROCS} processos | Repetição ${REP}/${REPS} ---"

        start_monitor "$TAG"
        # Dá 2s para o monitor ter pelo menos uma linha antes da carga começar.
        sleep 2

        python3 workload.py \
            --procs "$PROCS" \
            --time "$DURATION" \
            --mem-mb "$MEM_MB" \
            --warmup "$WARMUP" \
            --probe \
            --out-dir "$OUT_DIR" \
            --tag "$TAG"

        # Deixa o monitor capturar o rescaldo imediato (buffers, liberação de memória).
        sleep 1
        stop_monitor

        echo "[+] Rodada $TAG concluída. Cooldown ${COOLDOWN}s..."
        sleep "$COOLDOWN"
    done
done

echo
echo "================================================================"
echo "[✓] Experimento finalizado."
echo "    Resultados em: $OUT_DIR"
echo
echo "    Próximo passo:  python3 analise.py --dir $OUT_DIR"
echo "================================================================"
