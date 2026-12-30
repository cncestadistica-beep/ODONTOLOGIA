"""
Helper para sincronización modular por tablero.
Ejecuta las consultas SQL correspondientes a cada dominio y devuelve el JSON fresco.
Uso: python scripts/sync_target.py <especialistas|cisen|odontologia|procedimientos|asistencia> [año] [mes]
"""

import sys
import os
import json
import shutil
import subprocess

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

target = sys.argv[1].lower() if len(sys.argv) > 1 else 'all'
year = sys.argv[2] if len(sys.argv) > 2 else '2026'
month = sys.argv[3] if len(sys.argv) > 3 else 'Todos los Meses'

def sync_public_to_dist():
    if os.path.exists('dist/data') and os.path.exists('public/data'):
        try:
            shutil.copytree('public/data', 'dist/data', dirs_exist_ok=True)
        except Exception as e:
            sys.stderr.write(f"Aviso copiando public/data a dist/data: {e}\n")

try:
    if target == 'especialistas':
        # 1. Metricas y ordenes desde SQL
        subprocess.run([sys.executable, 'scripts/sync_db.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        # 2. Detalle de prescripciones y citas
        subprocess.run([sys.executable, 'scripts/sync_appointments_detail.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        sync_public_to_dist()
        with open('src/data/centralEspecialistasData.json', 'r', encoding='utf-8') as f:
            sys.stdout.write(f.read())

    elif target in ('cisen', 'odontologia'):
        # 1. Extraccion SQL directa de consultas y ordenamientos ambulatorios
        subprocess.run([sys.executable, 'scripts/sync_ambulatorio_from_db.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        # 2. Procesamiento de modelos y particiones mensuales
        subprocess.run(['node', 'process_ambulatorio_csv.js', '--year', year, '--month', month], check=True, shell=True, stdout=subprocess.DEVNULL)
        sync_public_to_dist()
        file_to_read = 'src/data/cisenData.json' if target == 'cisen' else 'src/data/odontologiaData.json'
        with open(file_to_read, 'r', encoding='utf-8') as f:
            sys.stdout.write(f.read())

    elif target in ('procedimientos', 'procedimientos-menores'):
        # 1. Extraccion directa de Quirofanos-V3-juan.sql
        subprocess.run([sys.executable, 'scripts/sync_procedimientos_menores.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        with open('src/data/procedimientosMenoresData.json', 'r', encoding='utf-8') as f:
            sys.stdout.write(f.read())

    elif target == 'asistencia':
        if os.path.exists('scripts/sync_attendance.py'):
            subprocess.run([sys.executable, 'scripts/sync_attendance.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        sys.stdout.write(json.dumps({"success": True, "message": f"Asistencias de {month} {year} sincronizadas"}))

    elif target in ('all', 'todos'):
        subprocess.run([sys.executable, 'scripts/sync_procedimientos_menores.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable, 'scripts/sync_db.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable, 'scripts/sync_appointments_detail.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable, 'scripts/sync_ambulatorio_from_db.py', '--year', year, '--month', month], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['node', 'process_ambulatorio_csv.js', '--year', year, '--month', month], check=True, shell=True, stdout=subprocess.DEVNULL)
        sync_public_to_dist()
        sys.stdout.write(json.dumps({"success": True, "message": f"Todos los tableros sincronizados exitosamente para {month} {year}"}))

    else:
        sys.stderr.write(f"Target desconocido: {target}\n")
        sys.exit(1)

except Exception as e:
    sys.stderr.write(f"Error sincronizando {target}: {str(e)}\n")
    sys.exit(1)
