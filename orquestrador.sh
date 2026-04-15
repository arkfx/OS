#!/bin/bash
# orchestrator.sh
# Automatiza os testes de concorrência

# Duração de cada teste em segundos
DURATION=30 
# Cenários de concorrência (quantidade de processos simultâneos)
SCENARIOS=(10 50 100 200 400)

echo "=== Iniciando Experimento de Sistemas Operacionais ==="
echo "Os testes demorarão cerca de $(( ${#SCENARIOS[@]} * DURATION )) segundos no total."

# Prepara ambiente
sudo apt update && sudo apt install -y python3 sysstat procps
chmod +x monitor.sh

for PROCS in "${SCENARIOS[@]}"; do
    CSV_FILE="resultado_${PROCS}_processos.csv"
    echo "---------------------------------------------------"
    echo "[*] Iniciando bateria com $PROCS processos simultâneos..."
    
    # 1. Inicia o monitoramento em background e pega o PID dele
    ./monitor.sh "$CSV_FILE" &
    MONITOR_PID=$!
    
    # 2. Executa a carga (bloqueia o terminal até terminar)
    python3 workload.py --procs "$PROCS" --time "$DURATION"
    
    # 3. Mata o processo de monitoramento ao fim da carga
    kill $MONITOR_PID
    
    echo "[+] Bateria concluída. Resultados salvos em $CSV_FILE"
    sleep 5 # Respiro para o SO limpar o escalonador antes da próxima rodada
done

echo "=== Todos os testes finalizados ==="
echo "Você pode baixar os arquivos .csv e gerar os gráficos no Excel/Python."