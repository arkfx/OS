#!/bin/bash
# monitor.sh
# Coleta métricas de CPU, Memória e Trocas de Contexto

OUTPUT_FILE=$1

# Escreve o cabeçalho no CSV
echo "Timestamp,Processos_Ativos,CPU_Usr(%),CPU_Sys(%),CPU_Wait(%),RAM_Livre(MB),Trocas_Contexto/s" > "$OUTPUT_FILE"

while true; do
    TIMESTAMP=$(date +"%H:%M:%S")
    
    # Conta total de processos rodando no SO
    PROCS_ACTIVE=$(ps -e | wc -l)
    
    # Extrai métricas usando vmstat (linha 2 contém os dados)
    # Colunas vmstat: us(13), sy(14), wa(16), cs(12)
    VMSTAT_OUT=$(vmstat 1 2 | tail -1)
    CPU_US=$(echo "$VMSTAT_OUT" | awk '{print $13}')
    CPU_SY=$(echo "$VMSTAT_OUT" | awk '{print $14}')
    CPU_WA=$(echo "$VMSTAT_OUT" | awk '{print $16}')
    CS=$(echo "$VMSTAT_OUT" | awk '{print $12}')
    
    # Extrai RAM livre em MB
    RAM_FREE=$(free -m | grep Mem | awk '{print $4}')
    
    # Salva no arquivo CSV
    echo "$TIMESTAMP,$PROCS_ACTIVE,$CPU_US,$CPU_SY,$CPU_WA,$RAM_FREE,$CS" >> "$OUTPUT_FILE"
    
    sleep 1
done