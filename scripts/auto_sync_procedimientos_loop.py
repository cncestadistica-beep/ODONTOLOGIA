"""
Servicio en segundo plano de sincronización continua para todos los tableros:
- Central de Especialistas (Ordenamientos_V3_Juan.sql y citas)
- Procedimientos Menores (Quirofanos-V3-juan.sql)
- CIS EMCALI y Odontología (Consulta_Externa_CIS_Odontologia_Optimizada.sql y ordenamientos)
Ejecuta la sincronización contra PostgreSQL periódicamente (por defecto cada 15 minutos)
y recompila la versión de producción para que el servicio web permanezca siempre actualizado.
"""

import os
import sys
import time
import subprocess

INTERVAL_MINUTES = int(os.getenv('SYNC_INTERVAL_MINUTES', '15'))
INTERVAL_SECONDS = INTERVAL_MINUTES * 60

print("=" * 70)
print("SERVICIO DE AUTO-ACTUALIZACION CONTINUA DE TODOS LOS TABLEROS")
print("CENTRAL DE ESPECIALISTAS - CIS EMCALI - ODONTOLOGIA - PROCEDIMIENTOS")
print(f"Intervalo de sincronización: cada {INTERVAL_MINUTES} minutos.")
print("=" * 70)

def run_step(name, cmd, shell=False):
    t0 = time.time()
    print(f"[{time.strftime('%H:%M:%S')}] Sincronizando {name}...")
    res = subprocess.run(cmd, capture_output=True, text=True, shell=shell)
    if res.returncode == 0:
        print(f"[{time.strftime('%H:%M:%S')}] ✓ {name} completado en {time.time()-t0:.1f}s.")
        return True
    else:
        err = res.stderr or res.stdout
        print(f"[{time.strftime('%H:%M:%S')}] [ERROR] en {name}: {err[:300]}")
        return False

while True:
    try:
        now_str = time.strftime('%Y-%m-%d %H:%M:%S')
        print(f"\n========================================================")
        print(f"[{now_str}] Iniciando ciclo de sincronización automática...")
        print(f"========================================================")
        
        # 1. Procedimientos Menores
        run_step("Procedimientos Menores", [sys.executable, 'scripts/sync_procedimientos_menores.py'])

        # 2. Central de Especialistas
        run_step("Central de Especialistas (Métricas)", [sys.executable, 'scripts/sync_db.py'])
        run_step("Central de Especialistas (Detalle)", [sys.executable, 'scripts/sync_appointments_detail.py'])

        # 3. CIS EMCALI y Odontología
        run_step("Ambulatorio SQL (CIS y Odonto)", [sys.executable, 'scripts/sync_ambulatorio_from_db.py'])
        run_step("Modelos Ambulatorios", ['node', 'process_ambulatorio_csv.js'], shell=True)

        # 4. Compilación frontend para reflejar en el servicio web
        run_step("Recompilación frontend (npm run build)", ['npm.cmd', 'run', 'build'], shell=True)

        print(f"\n[Ciclo Completado] Próxima sincronización en {INTERVAL_MINUTES} minutos.")
        time.sleep(INTERVAL_SECONDS)
    except KeyboardInterrupt:
        print("\nServicio de auto-actualización detenido por el usuario.")
        break
    except Exception as e:
        print(f"[ERROR INESPERADO]: {e}")
        time.sleep(60)
