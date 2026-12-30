"""Read-only attendance snapshot: one appointment, one consultation category."""
import json
import os
import calendar
import argparse
from pathlib import Path
import psycopg2
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')

MONTH_NAMES = [
    'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
    'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'
]

def sync_attendance(target_year=2026, target_month='Todos los Meses'):
    yr = int(target_year) if str(target_year).isdigit() else 2026
    m_clean = (str(target_month) or '').strip().capitalize()
    target_month_num = None

    if m_clean in MONTH_NAMES:
        target_month_num = MONTH_NAMES.index(m_clean) + 1
    elif m_clean.isdigit() and 1 <= int(m_clean) <= 12:
        target_month_num = int(m_clean)

    if target_month_num is not None:
        last_day = calendar.monthrange(yr, target_month_num)[1]
        start_date = f"{yr}-{target_month_num:02d}-01 00:00:00"
        end_date = f"{yr}-{target_month_num:02d}-{last_day:02d} 23:59:59"
        filter_label = f"{MONTH_NAMES[target_month_num - 1]} {yr}"
    else:
        start_date = f"{yr}-01-01 00:00:00"
        end_date = f"{yr}-12-31 23:59:59"
        filter_label = f"todo el año {yr}"

    print(f"Sincronizando Asistencia: {filter_label} ({start_date} a {end_date})...")

    with psycopg2.connect(host=os.environ['DB_HOST'], port=os.getenv('DB_PORT', '5432'),
                         dbname=os.environ['DB_NAME'], user=os.environ['DB_USER'],
                         password=os.environ['DB_PASSWORD'], connect_timeout=15) as conn:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute(f"""
              WITH appointments AS (
                SELECT EXTRACT(year FROM c.fecha_hora)::int AS year,
                       EXTRACT(month FROM c.fecha_hora)::int AS month,
                       COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') AS specialty,
                       TRIM(t.nombre) AS specialist,
                       c.ind_cumplida = 'S' AS attended,
                       CASE WHEN c.servicio LIKE '8902%' OR c.ind_primera_vez = 'S'
                              OR EXISTS (SELECT 1 FROM servicio s WHERE s.servicio=c.servicio
                                AND s.concepto=c.concepto AND s.descripcion ILIKE '%PRIMERA VEZ%')
                            THEN 'primeraVez'
                            WHEN c.servicio LIKE '8903%'
                              OR EXISTS (SELECT 1 FROM servicio s WHERE s.servicio=c.servicio
                                AND s.concepto=c.concepto AND s.descripcion ILIKE '%CONTROL%')
                            THEN 'control' ELSE 'otras' END AS kind
                FROM cita c
                JOIN tercero t ON t.tercero=c.tercero
                LEFT JOIN especialidad e ON e.especialidad=COALESCE(c.especialidad,t.especialidad)
                WHERE c.concepto='HONO' AND c.estado='A' AND t.tercero NOT IN ('55555')
                  AND c.fecha_hora >= '{start_date}' AND c.fecha_hora <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
              )
              SELECT year,month,specialty,specialist,kind,
                     COUNT(*) FILTER (WHERE attended),
                     COUNT(*) FILTER (WHERE attended IS NOT TRUE)
              FROM appointments GROUP BY year,month,specialty,specialist,kind
              ORDER BY year,month,specialty,specialist,kind
            """)
            new_rows = [dict(zip(['year','month','specialty','specialist','kind','yes','no'], row))
                        for row in cur.fetchall()]

    out_file = ROOT / 'public' / 'attendance-snapshot.json'
    dist_file = ROOT / 'dist' / 'attendance-snapshot.json'

    existing_rows = []
    if out_file.exists():
        try:
            existing_rows = json.loads(out_file.read_text(encoding='utf-8'))
        except Exception:
            existing_rows = []

    if target_month_num is not None:
        merged = [r for r in existing_rows if not (r.get('year') == yr and r.get('month') == target_month_num)]
        merged.extend(new_rows)
    else:
        merged = [r for r in existing_rows if r.get('year') != yr]
        merged.extend(new_rows)

    out_file.write_text(json.dumps(merged, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    if dist_file.parent.exists():
        dist_file.write_text(json.dumps(merged, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')

    print(f'Attendance snapshot: {len(new_rows)} filas para {filter_label} ({len(merged)} filas consolidadas).')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Sincronizar snapshot de asistencias")
    parser.add_argument('--year', default='2026', help="Año")
    parser.add_argument('--month', default='Todos los Meses', help="Mes")
    args, _ = parser.parse_known_args()

    sync_attendance(target_year=args.year, target_month=args.month)
