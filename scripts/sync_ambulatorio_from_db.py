"""
Script para sincronizar consultas y ordenamientos ambulatorios (CIS EMCALI y Odontología)
directamente desde PostgreSQL usando los archivos SQL optimizados:
- Consulta_Externa_CIS_Odontologia_Optimizada.sql -> consultas_ambulatorio.csv
- Ordenamientos_CIS_Odontologia_Optimizada.sql     -> ordenamientos_ambulatorio.csv
Soporta filtrado por mes y año para actualizaciones ultrarrápidas bajo demanda.
"""

import os
import sys
import csv
import time
import re
import calendar
import argparse
import psycopg2
from dotenv import load_dotenv

load_dotenv()

MONTH_NAMES = [
    'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
    'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'
]

def sync_ambulatorio(target_year=2026, target_month='Todos los Meses'):
    DB_HOST = os.getenv('DB_HOST', '172.21.21.37')
    DB_PORT = os.getenv('DB_PORT', '5432')
    DB_NAME = os.getenv('DB_NAME', 'icosalud_quinta')
    DB_USER = os.getenv('DB_USER', 'postgres')
    DB_PASSWORD = os.getenv('DB_PASSWORD')

    # Parse month
    m_clean = (str(target_month) or '').strip().capitalize()
    target_month_num = None
    target_month_name = 'Todos los Meses'

    if m_clean in MONTH_NAMES:
        target_month_num = MONTH_NAMES.index(m_clean) + 1
        target_month_name = m_clean
    elif m_clean.isdigit() and 1 <= int(m_clean) <= 12:
        target_month_num = int(m_clean)
        target_month_name = MONTH_NAMES[target_month_num - 1]

    if target_month_num is not None:
        last_day = calendar.monthrange(target_year, target_month_num)[1]
        start_date = f"{target_year}-{target_month_num:02d}-01 00:00:00"
        end_date = f"{target_year}-{target_month_num:02d}-{last_day:02d} 23:59:59"
        filter_label = f"{target_month_name} {target_year}"
    else:
        start_date = f"{target_year}-01-01 00:00:00"
        end_date = f"{target_year}-12-31 23:59:59"
        filter_label = f"todo el año {target_year}"

    print(f"Sincronizando ambulatorio: {filter_label.upper()} ({start_date} a {end_date})")
    print(f"Conectando a {DB_HOST}:{DB_PORT}/{DB_NAME}...")
    conn = psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
    )
    conn.set_client_encoding('LATIN9')
    cur = conn.cursor()

    # 1. Consultas Ambulatorias (CIS EMCALI y Odontología)
    sql_consultas_path = 'Consulta_Externa_CIS_Odontologia_Optimizada.sql'
    if os.path.exists(sql_consultas_path):
        print(f"[1/2] Extrayendo consultas ambulatorias para {filter_label}...")
        t0 = time.time()
        with open(sql_consultas_path, 'r', encoding='utf-8') as f:
            sql_consultas = f.read()

        # Inyectar rango de fechas filtrado dinámico
        sql_consultas = re.sub(
            r"cita\.fecha_hora\s*>=\s*'[^']+'\s*AND\s*cita\.fecha_hora\s*<=\s*CURRENT_TIMESTAMP",
            f"cita.fecha_hora >= '{start_date}' AND cita.fecha_hora <= '{end_date}' AND cita.fecha_hora <= CURRENT_TIMESTAMP",
            sql_consultas,
            flags=re.IGNORECASE
        )

        cur.execute(sql_consultas)
        headers = [desc[0] for desc in cur.description]
        
        out_csv = 'consultas_ambulatorio.csv'
        with open(out_csv, 'w', encoding='utf-8', newline='') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(headers)
            count = 0
            while True:
                rows = cur.fetchmany(10000)
                if not rows:
                    break
                writer.writerows(rows)
                count += len(rows)

        print(f"      [OK] {count} consultas exportadas a {out_csv} en {time.time()-t0:.2f}s")
    else:
        print(f"[!] No se encontró {sql_consultas_path}")

    # 2. Ordenamientos Ambulatorios (CIS EMCALI y Odontología)
    sql_orden_path = 'Ordenamientos_CIS_Odontologia_Optimizada.sql'
    if os.path.exists(sql_orden_path):
        print(f"[2/2] Extrayendo ordenamientos ambulatorios para {filter_label}...")
        t0 = time.time()
        with open(sql_orden_path, 'r', encoding='utf-8') as f:
            sql_orden = f.read()

        # Inyectar rango de fechas filtrado dinámico
        sql_orden = re.sub(
            r"formula_encabezado\.fecha_formula\s*>=\s*'[^']+'\s*AND\s*formula_encabezado\.fecha_formula\s*<=\s*CURRENT_TIMESTAMP",
            f"formula_encabezado.fecha_formula >= '{start_date}' AND formula_encabezado.fecha_formula <= '{end_date}' AND formula_encabezado.fecha_formula <= CURRENT_TIMESTAMP",
            sql_orden,
            flags=re.IGNORECASE
        )

        cur.execute(sql_orden)
        headers = [desc[0] for desc in cur.description]

        out_csv = 'ordenamientos_ambulatorio.csv'
        with open(out_csv, 'w', encoding='utf-8', newline='') as f:
            writer = csv.writer(f, delimiter=';')
            writer.writerow(headers)
            count = 0
            while True:
                rows = cur.fetchmany(10000)
                if not rows:
                    break
                writer.writerows(rows)
                count += len(rows)

        print(f"      [OK] {count} ordenes exportadas a {out_csv} en {time.time()-t0:.2f}s")
    else:
        print(f"[!] No se encontró {sql_orden_path}")

    cur.close()
    conn.close()
    print("Sincronización ambulatoria desde PostgreSQL completada exitosamente.")

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Sincronizar Ambulatorio (CIS EMCALI y Odontología)")
    parser.add_argument('--year', default='2026', help="Año a sincronizar")
    parser.add_argument('--month', default='Todos los Meses', help="Mes a sincronizar")
    args, _ = parser.parse_known_args()

    sync_ambulatorio(target_year=int(args.year) if str(args.year).isdigit() else 2026, target_month=args.month)
