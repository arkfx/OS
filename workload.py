# workload.py
import multiprocessing
import time
import math
import sys
import argparse

def stress_worker(worker_id, duration):
    """Estressa a CPU e aloca memória simultaneamente."""
    end_time = time.time() + duration
    
    # Estresse de Memória: Aloca aproximadamente ~50MB por processo
    dummy_memory = ['A' * 1024 * 1024 for _ in range(50)]
    
    # Estresse de CPU: Cálculos contínuos
    while time.time() < end_time:
        math.factorial(5000) 
        
    del dummy_memory # Libera a memória ao fim

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Gerador de carga para o trabalho de SO")
    parser.add_argument('--procs', type=int, required=True, help='Número de processos')
    parser.add_argument('--time', type=int, required=True, help='Duração em segundos')
    args = parser.parse_args()

    print(f"Iniciando {args.procs} processos por {args.time} segundos...")
    
    processes = []
    for i in range(args.procs):
        p = multiprocessing.Process(target=stress_worker, args=(i, args.time))
        processes.append(p)
        p.start()

    for p in processes:
        p.join()
        
    print("Carga finalizada.")