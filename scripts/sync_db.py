"""
Script de sincronización de datos de PostgreSQL a JSON para Central de Especialistas.
Integra la consulta exacta de Ordenamientos (Ordenamientos_V3_Juan.sql) y Citas de Especialistas.
Soporta filtrado por mes y año para actualizaciones ultrarrápidas bajo demanda.
"""

import os
import sys
import json
import time
import calendar
import argparse
import psycopg2
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

DB_HOST = os.getenv('DB_HOST', '172.21.21.37')
DB_PORT = os.getenv('DB_PORT', '5432')
DB_NAME = os.getenv('DB_NAME', 'icosalud_quinta')
DB_USER = os.getenv('DB_USER', 'postgres')
DB_PASSWORD = os.getenv('DB_PASSWORD')

MESES = ['', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']

def sync_data(target_year=2026, target_month='Todos los Meses'):
    t0 = time.time()
    
    # Parse month
    m_clean = (str(target_month) or '').strip().capitalize()
    target_month_num = None
    target_month_name = 'Todos los Meses'

    if m_clean in MESES and m_clean:
        target_month_num = MESES.index(m_clean)
        target_month_name = m_clean
    elif m_clean.isdigit() and 1 <= int(m_clean) <= 12:
        target_month_num = int(m_clean)
        target_month_name = MESES[target_month_num]

    if target_month_num is not None:
        last_day = calendar.monthrange(target_year, target_month_num)[1]
        start_date = f"{target_year}-{target_month_num:02d}-01 00:00:00"
        end_date = f"{target_year}-{target_month_num:02d}-{last_day:02d} 23:59:59"
        filter_label = f"{target_month_name} {target_year}"
    else:
        start_date = f"{target_year}-01-01 00:00:00"
        end_date = f"{target_year}-12-31 23:59:59"
        filter_label = f"todo el año {target_year}"

    print(f"Sincronizando Central de Especialistas: {filter_label.upper()} ({start_date} a {end_date})")
    print(f"Conectando a {DB_HOST}:{DB_PORT}/{DB_NAME}...")
    conn = psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
    )
    cur = conn.cursor()

    # 1. Specialists list
    print("1/7. Obteniendo lista de especialistas...")
    cur.execute(f'''
    SELECT DISTINCT t.tercero, TRIM(t.nombre) as nombre, COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') as esp
    FROM cita c
    JOIN tercero t ON t.tercero = c.tercero
    LEFT JOIN especialidad e ON e.especialidad = COALESCE(c.especialidad, t.especialidad)
    WHERE c.concepto = 'HONO' AND c.estado = 'A' AND t.tercero NOT IN ('55555')
      AND c.fecha_hora >= '{target_year}-01-01'
    ORDER BY nombre;
    ''')
    specialists = [{'id': str(r[0]), 'name': r[1], 'specialty': r[2]} for r in cur.fetchall() if r[1]]

    # 2. Specialties list
    print("2/7. Obteniendo lista de especialidades...")
    cur.execute(f'''
    SELECT DISTINCT COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') as esp
    FROM cita c
    JOIN tercero t ON t.tercero = c.tercero
    LEFT JOIN especialidad e ON e.especialidad = COALESCE(c.especialidad, t.especialidad)
    WHERE c.concepto = 'HONO' AND c.estado = 'A' AND t.tercero NOT IN ('55555')
      AND c.fecha_hora >= '{target_year}-01-01'
    ORDER BY esp;
    ''')
    specialties = [r[0] for r in cur.fetchall() if r[0]]

    # 3. Monthly metrics for citas
    print(f"3/7. Extrayendo métricas de citas ({filter_label})...")
    cur.execute(f'''
    WITH clean_citas AS (
        SELECT 
            c.fecha_hora,
            EXTRACT(year FROM c.fecha_hora)::int as anio,
            EXTRACT(month FROM c.fecha_hora)::int as mes,
            DATE(c.fecha_hora) as dia,
            c.tercero as doc_medico,
            COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') as especialidad,
            c.servicio as cups_codigo,
            COALESCE(TRIM(s.descripcion), c.servicio) as cups_nombre,
            c.ind_cumplida,
            CASE 
                WHEN s.descripcion ILIKE '%PRIMERA VEZ%' OR c.servicio LIKE '8902%' OR c.ind_primera_vez = 'S' THEN 'PRIMERA_VEZ'
                WHEN s.descripcion ILIKE '%CONTROL%' OR c.servicio LIKE '8903%' THEN 'CONTROL'
                ELSE 'OTRA'
            END as tipo_consulta
        FROM cita c
        JOIN tercero t ON t.tercero = c.tercero
        LEFT JOIN especialidad e ON e.especialidad = COALESCE(c.especialidad, t.especialidad)
        LEFT JOIN servicio s ON s.servicio = c.servicio AND s.concepto = c.concepto
        WHERE c.concepto = 'HONO'
          AND c.estado = 'A'
          AND t.tercero NOT IN ('55555')
          AND c.fecha_hora >= '{start_date}'
          AND c.fecha_hora <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
    )
    SELECT 
        anio, 
        mes, 
        COUNT(*) as total_hono,
        COUNT(CASE WHEN ind_cumplida = 'S' THEN 1 END) as realizadas,
        COUNT(CASE WHEN tipo_consulta = 'PRIMERA_VEZ' THEN 1 END) as primera_vez,
        COUNT(CASE WHEN tipo_consulta = 'CONTROL' THEN 1 END) as control
    FROM clean_citas
    GROUP BY anio, mes
    ORDER BY anio, mes;
    ''')
    citas_monthly = {}
    for anio, mes, total_hono, realizadas, primera_vez, control in cur.fetchall():
        citas_monthly[(anio, mes)] = {
            'totalHonorarios': total_hono,
            'consultasRealizadas': realizadas,
            'consultasPrimeraVez': primera_vez,
            'consultasControl': control
        }

    # 4. Extract Orders according to Ordenamientos_V3_Juan.sql
    print(f"4/7. Extrayendo ordenamientos médicos ({filter_label})...")
    cur.execute(f'''
    WITH clean_orders AS (
        SELECT 
            EXTRACT(year FROM fe.fecha_formula)::int as anio,
            EXTRACT(month FROM fe.fecha_formula)::int as mes,
            COALESCE(TRIM(esp.descripcion), 'MEDICINA GENERAL') as especialidad_nombre,
            COALESCE(TRIM(t.nombre), TRIM(us.nombre)) as medico_nombre,
            c.concepto
        FROM formula_detalle fd
        JOIN formula_encabezado fe ON fd.registro = fe.registro AND fd.formula = fe.formula
        JOIN concepto c ON fd.concepto = c.concepto
        JOIN registro r ON fd.registro = r.registro
        JOIN unidad_servicio u ON r.unidad_servicio = u.unidad_servicio
        LEFT JOIN usuario us ON fe.usuario = us.usuario
        LEFT JOIN tercero t ON t.tercero = COALESCE(fe.medico, us.tercero_citas, us.medico, us.documento, fe.usuario)
        LEFT JOIN especialidad esp ON COALESCE(t.especialidad, us.especialidad) = esp.especialidad
        WHERE fe.ind_aprobada = 'S'
          AND fe.fecha_formula >= '{start_date}' AND fe.fecha_formula <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
          AND u.unidad_servicio IN ('11','16','21')
    )
    SELECT 
        anio,
        mes,
        COUNT(CASE WHEN concepto = 'MEDI' THEN 1 END) as medi,
        COUNT(CASE WHEN concepto = 'LABO' THEN 1 END) as labo,
        COUNT(CASE WHEN concepto = 'HONO' THEN 1 END) as hono,
        COUNT(CASE WHEN concepto = 'PRQX' THEN 1 END) as prqx,
        COUNT(CASE WHEN concepto = 'ECOG' THEN 1 END) as ecog,
        COUNT(CASE WHEN concepto IN ('IMAG', 'TOMO', 'RMAG', 'CARD', 'OTDX') THEN 1 END) as imag,
        COUNT(*) as total
    FROM clean_orders
    GROUP BY anio, mes
    ORDER BY anio, mes;
    ''')
    orders_monthly = {}
    for anio, mes, medi, labo, hono, prqx, ecog, imag, total in cur.fetchall():
        orders_monthly[(anio, mes)] = {
            'medicamentos': medi,
            'laboratorios': labo,
            'honorarios': hono,
            'procedimientos': prqx,
            'ecografias': ecog,
            'imagenes': imag,
            'total': total
        }

    # 4b. Orders by Specialty
    cur.execute(f'''
    WITH clean_orders AS (
        SELECT 
            EXTRACT(year FROM fe.fecha_formula)::int as anio,
            EXTRACT(month FROM fe.fecha_formula)::int as mes,
            COALESCE(TRIM(esp.descripcion), 'MEDICINA GENERAL') as especialidad_nombre,
            c.concepto
        FROM formula_detalle fd
        JOIN formula_encabezado fe ON fd.registro = fe.registro AND fd.formula = fe.formula
        JOIN concepto c ON fd.concepto = c.concepto
        JOIN registro r ON fd.registro = r.registro
        JOIN unidad_servicio u ON r.unidad_servicio = u.unidad_servicio
        LEFT JOIN usuario us ON fe.usuario = us.usuario
        LEFT JOIN tercero t ON t.tercero = COALESCE(fe.medico, us.tercero_citas, us.medico, us.documento, fe.usuario)
        LEFT JOIN especialidad esp ON COALESCE(t.especialidad, us.especialidad) = esp.especialidad
        WHERE fe.ind_aprobada = 'S'
          AND fe.fecha_formula >= '{start_date}' AND fe.fecha_formula <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
          AND u.unidad_servicio IN ('11','16','21')
    )
    SELECT 
        anio,
        mes,
        especialidad_nombre,
        COUNT(CASE WHEN concepto = 'MEDI' THEN 1 END) as medi,
        COUNT(CASE WHEN concepto = 'LABO' THEN 1 END) as labo,
        COUNT(CASE WHEN concepto = 'HONO' THEN 1 END) as hono,
        COUNT(CASE WHEN concepto = 'PRQX' THEN 1 END) as prqx,
        COUNT(CASE WHEN concepto = 'ECOG' THEN 1 END) as ecog,
        COUNT(CASE WHEN concepto IN ('IMAG', 'TOMO', 'RMAG', 'CARD', 'OTDX') THEN 1 END) as imag,
        COUNT(*) as total
    FROM clean_orders
    GROUP BY anio, mes, especialidad_nombre
    ORDER BY anio, mes, especialidad_nombre;
    ''')
    orders_by_specialty = {}
    for anio, mes, esp, medi, labo, hono, prqx, ecog, imag, total in cur.fetchall():
        key = f'{anio}_{mes}_{esp}'
        orders_by_specialty[key] = {
            'medicamentos': medi,
            'laboratorios': labo,
            'honorarios': hono,
            'procedimientos': prqx,
            'ecografias': ecog,
            'imagenes': imag,
            'total': total
        }

    # 4c. Orders by Specialist (Doctor)
    cur.execute(f'''
    WITH clean_orders AS (
        SELECT 
            EXTRACT(year FROM fe.fecha_formula)::int as anio,
            EXTRACT(month FROM fe.fecha_formula)::int as mes,
            COALESCE(TRIM(t.nombre), TRIM(us.nombre)) as medico_nombre,
            COALESCE(TRIM(esp.descripcion), 'MEDICINA GENERAL') as especialidad_nombre,
            c.concepto
        FROM formula_detalle fd
        JOIN formula_encabezado fe ON fd.registro = fe.registro AND fd.formula = fe.formula
        JOIN concepto c ON fd.concepto = c.concepto
        JOIN registro r ON fd.registro = r.registro
        JOIN unidad_servicio u ON r.unidad_servicio = u.unidad_servicio
        LEFT JOIN usuario us ON fe.usuario = us.usuario
        LEFT JOIN tercero t ON t.tercero = COALESCE(fe.medico, us.tercero_citas, us.medico, us.documento, fe.usuario)
        LEFT JOIN especialidad esp ON COALESCE(t.especialidad, us.especialidad) = esp.especialidad
        WHERE fe.ind_aprobada = 'S'
          AND fe.fecha_formula >= '{start_date}' AND fe.fecha_formula <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
          AND u.unidad_servicio IN ('11','16','21')
    )
    SELECT 
        anio,
        mes,
        medico_nombre,
        especialidad_nombre,
        COUNT(CASE WHEN concepto = 'MEDI' THEN 1 END) as medi,
        COUNT(CASE WHEN concepto = 'LABO' THEN 1 END) as labo,
        COUNT(CASE WHEN concepto = 'HONO' THEN 1 END) as hono,
        COUNT(CASE WHEN concepto = 'PRQX' THEN 1 END) as prqx,
        COUNT(CASE WHEN concepto = 'ECOG' THEN 1 END) as ecog,
        COUNT(CASE WHEN concepto IN ('IMAG', 'TOMO', 'RMAG', 'CARD', 'OTDX') THEN 1 END) as imag,
        COUNT(*) as total
    FROM clean_orders
    GROUP BY anio, mes, medico_nombre, especialidad_nombre
    ORDER BY anio, mes, medico_nombre;
    ''')
    orders_by_specialist = {}
    doctors_with_orders = set()
    for anio, mes, med, esp, medi, labo, hono, prqx, ecog, imag, total in cur.fetchall():
        if not med:
            continue
        key = f'{anio}_{mes}_{med}'
        orders_by_specialist[key] = {
            'medicamentos': medi,
            'laboratorios': labo,
            'honorarios': hono,
            'procedimientos': prqx,
            'ecografias': ecog,
            'imagenes': imag,
            'total': total
        }
        doctors_with_orders.add((med, esp))

    # 5. Breakdown by (anio, mes, especialidad) for Citas
    print("5/7. Agrupando citas por especialidad y especialista...")
    cur.execute(f'''
    SELECT 
        EXTRACT(year FROM c.fecha_hora)::int as anio,
        EXTRACT(month FROM c.fecha_hora)::int as mes,
        COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') as esp,
        COUNT(*) as total_hono,
        COUNT(CASE WHEN c.ind_cumplida = 'S' THEN 1 END) as realizadas,
        COUNT(CASE WHEN s.descripcion ILIKE '%PRIMERA VEZ%' OR c.servicio LIKE '8902%' OR c.ind_primera_vez = 'S' THEN 1 END) as primera_vez,
        COUNT(CASE WHEN s.descripcion ILIKE '%CONTROL%' OR c.servicio LIKE '8903%' THEN 1 END) as control
    FROM cita c
    JOIN tercero t ON t.tercero = c.tercero
    LEFT JOIN especialidad e ON e.especialidad = COALESCE(c.especialidad, t.especialidad)
    LEFT JOIN servicio s ON s.servicio = c.servicio AND s.concepto = c.concepto
    WHERE c.concepto = 'HONO' AND c.estado = 'A' AND t.tercero NOT IN ('55555')
      AND c.fecha_hora >= '{start_date}' AND c.fecha_hora <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
    GROUP BY anio, mes, esp;
    ''')
    by_specialty = {}
    for anio, mes, esp, total, real, pvez, ctrl in cur.fetchall():
        key = f'{anio}_{mes}_{esp}'
        by_specialty[key] = {
            'totalHonorarios': total,
            'consultasRealizadas': real,
            'consultasPrimeraVez': pvez,
            'consultasControl': ctrl
        }

    # 6. Breakdown by (anio, mes, medico) for Citas & TableData
    print("6/7. Agrupando médicos y tabla de datos...")
    cur.execute(f'''
    SELECT 
        EXTRACT(year FROM c.fecha_hora)::int as anio,
        EXTRACT(month FROM c.fecha_hora)::int as mes,
        TRIM(t.nombre) as medico,
        COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') as esp,
        COUNT(*) as total_hono,
        COUNT(CASE WHEN c.ind_cumplida = 'S' THEN 1 END) as realizadas,
        COUNT(CASE WHEN s.descripcion ILIKE '%PRIMERA VEZ%' OR c.servicio LIKE '8902%' OR c.ind_primera_vez = 'S' THEN 1 END) as primera_vez,
        COUNT(CASE WHEN s.descripcion ILIKE '%CONTROL%' OR c.servicio LIKE '8903%' THEN 1 END) as control
    FROM cita c
    JOIN tercero t ON t.tercero = c.tercero
    LEFT JOIN especialidad e ON e.especialidad = COALESCE(c.especialidad, t.especialidad)
    LEFT JOIN servicio s ON s.servicio = c.servicio AND s.concepto = c.concepto
    WHERE c.concepto = 'HONO' AND c.estado = 'A' AND t.tercero NOT IN ('55555')
      AND c.fecha_hora >= '{start_date}' AND c.fecha_hora <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
    GROUP BY anio, mes, medico, esp
    ORDER BY anio DESC, mes DESC, total_hono DESC;
    ''')
    by_specialist = {}
    table_data = []
    for anio, mes, med, esp, total, real, pvez, ctrl in cur.fetchall():
        key = f'{anio}_{mes}_{med}'
        if key not in by_specialist:
            by_specialist[key] = {
                'totalHonorarios': 0,
                'consultasRealizadas': 0,
                'consultasPrimeraVez': 0,
                'consultasControl': 0
            }
        by_specialist[key]['totalHonorarios'] += total
        by_specialist[key]['consultasRealizadas'] += real
        by_specialist[key]['consultasPrimeraVez'] += pvez
        by_specialist[key]['consultasControl'] += ctrl

        table_data.append({
            'anio': anio,
            'mes': MESES[mes],
            'especialista': med,
            'especialidad': esp,
            'totalCitas': total,
            'realizadas': real,
            'primeraVez': pvez,
            'control': ctrl
        })

    # 7. Attendance Aggregations
    print(f"7/7. Extrayendo datos de asistencia ({filter_label})...")
    cur.execute(f'''
    SELECT 
        EXTRACT(year FROM c.fecha_hora)::int as anio,
        EXTRACT(month FROM c.fecha_hora)::int as mes,
        COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') as esp,
        TRIM(t.nombre) as med,
        c.ind_cumplida = 'S' as cumplida,
        CASE 
            WHEN s.descripcion ILIKE '%PRIMERA VEZ%' OR c.servicio LIKE '8902%' OR c.ind_primera_vez = 'S' THEN '1ra Vez'
            WHEN s.descripcion ILIKE '%CONTROL%' OR c.servicio LIKE '8903%' THEN 'Control'
            ELSE 'Otra'
        END as tipo,
        COUNT(*) as total
    FROM cita c
    JOIN tercero t ON t.tercero = c.tercero
    LEFT JOIN especialidad e ON e.especialidad = COALESCE(c.especialidad, t.especialidad)
    LEFT JOIN servicio s ON s.servicio = c.servicio AND s.concepto = c.concepto
    WHERE c.concepto = 'HONO' AND c.estado = 'A' AND t.tercero NOT IN ('55555')
      AND c.fecha_hora >= '{start_date}' AND c.fecha_hora <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
    GROUP BY anio, mes, esp, med, cumplida, tipo;
    ''')

    attendance_by_ym = {str(target_year): {m: {'total': 0, 'si': {'total': 0, 'primeraVez': 0, 'control': 0}, 'no': {'total': 0, 'primeraVez': 0, 'control': 0}} for m in MESES if m}}
    attendance_by_spec = {}
    attendance_by_doc = {}

    for anio, mes, esp, med, cumplida, tipo, count in cur.fetchall():
        if mes < 1 or mes > 12:
            continue
        anio_str = str(anio)
        mes_nom = MESES[mes]
        side = 'si' if cumplida else 'no'

        if anio_str in attendance_by_ym and mes_nom in attendance_by_ym[anio_str]:
            ym_entry = attendance_by_ym[anio_str][mes_nom]
            ym_entry['total'] += count
            ym_entry[side]['total'] += count
            if tipo == '1ra Vez':
                ym_entry[side]['primeraVez'] += count
            elif tipo == 'Control':
                ym_entry[side]['control'] += count

        spec_key = f'{anio}_{mes}_{esp}'
        if spec_key not in attendance_by_spec:
            attendance_by_spec[spec_key] = {
                'total': 0,
                'si': {'total': 0, 'primeraVez': 0, 'control': 0},
                'no': {'total': 0, 'primeraVez': 0, 'control': 0}
            }
        attendance_by_spec[spec_key]['total'] += count
        attendance_by_spec[spec_key][side]['total'] += count
        if tipo == '1ra Vez':
            attendance_by_spec[spec_key][side]['primeraVez'] += count
        elif tipo == 'Control':
            attendance_by_spec[spec_key][side]['control'] += count

        doc_key = f'{anio}_{mes}_{med}'
        if doc_key not in attendance_by_doc:
            attendance_by_doc[doc_key] = {
                'total': 0,
                'si': {'total': 0, 'primeraVez': 0, 'control': 0},
                'no': {'total': 0, 'primeraVez': 0, 'control': 0}
            }
        attendance_by_doc[doc_key]['total'] += count
        attendance_by_doc[doc_key][side]['total'] += count
        if tipo == '1ra Vez':
            attendance_by_doc[doc_key][side]['primeraVez'] += count
        elif tipo == 'Control':
            attendance_by_doc[doc_key][side]['control'] += count

    # Cargar archivo existente para hacer merge limpio
    out_file = 'src/data/centralEspecialistasData.json'
    if os.path.exists(out_file):
        try:
            with open(out_file, 'r', encoding='utf-8') as f:
                result = json.load(f)
        except Exception:
            result = {}
    else:
        result = {}

    if 'years' not in result: result['years'] = [2026, 2025, 2024]
    if 'months' not in result: result['months'] = [m for m in MESES if m]
    if 'orderingGroups' not in result:
        result['orderingGroups'] = ['Medicamentos', 'Laboratorio Clínico', 'Honorarios Médicos', 'Procedimientos Quirúrgicos', 'Ecografías', 'Imágenes Diagnósticas']

    if 'dataByYearMonth' not in result: result['dataByYearMonth'] = {}
    if str(target_year) not in result['dataByYearMonth']: result['dataByYearMonth'][str(target_year)] = {}

    if 'ordersBySpecialty' not in result: result['ordersBySpecialty'] = {}
    if 'ordersBySpecialist' not in result: result['ordersBySpecialist'] = {}
    if 'bySpecialty' not in result: result['bySpecialty'] = {}
    if 'bySpecialist' not in result: result['bySpecialist'] = {}
    if 'tableData' not in result: result['tableData'] = []
    if 'attendanceByYM' not in result: result['attendanceByYM'] = {}
    if str(target_year) not in result['attendanceByYM']: result['attendanceByYM'][str(target_year)] = {}
    if 'attendanceBySpecialty' not in result: result['attendanceBySpecialty'] = {}
    if 'attendanceBySpecialist' not in result: result['attendanceBySpecialist'] = {}

    if target_month_num is not None:
        # Merge de UN SOLO MES
        # 1. tableData
        result['tableData'] = [
            r for r in result['tableData']
            if not (r.get('anio') == target_year and r.get('mes') == target_month_name)
        ]
        result['tableData'].extend(table_data)

        # 2. dataByYearMonth
        cdata = citas_monthly.get((target_year, target_month_num), {'totalHonorarios': 0, 'consultasRealizadas': 0, 'consultasPrimeraVez': 0, 'consultasControl': 0})
        odata = orders_monthly.get((target_year, target_month_num), {'medicamentos': 0, 'laboratorios': 0, 'honorarios': 0, 'procedimientos': 0, 'ecografias': 0, 'imagenes': 0, 'total': 0})
        result['dataByYearMonth'][str(target_year)][target_month_name] = {
            'totalHonorarios': cdata['totalHonorarios'],
            'totalLaboratorios': odata['laboratorios'],
            'totalMedicamentos': odata['medicamentos'],
            'totalConsultasRealizadas': cdata['consultasRealizadas'],
            'totalConsultasPrimeraVez': cdata['consultasPrimeraVez'],
            'totalConsultasControl': cdata['consultasControl'],
            'orders': {
                'medicamentos': odata['medicamentos'],
                'laboratorios': odata['laboratorios'],
                'honorarios': odata['honorarios'],
                'procedimientos': odata['procedimientos'],
                'ecografias': odata['ecografias'],
                'imagenes': odata['imagenes']
            }
        }

        # 3. Diccionarios de desglose
        prefix = f'{target_year}_{target_month_num}_'
        for f_name, new_dict in [
            ('ordersBySpecialty', orders_by_specialty),
            ('ordersBySpecialist', orders_by_specialist),
            ('bySpecialty', by_specialty),
            ('bySpecialist', by_specialist),
            ('attendanceBySpecialty', attendance_by_spec),
            ('attendanceBySpecialist', attendance_by_doc)
        ]:
            keys_to_del = [k for k in result[f_name].keys() if k.startswith(prefix)]
            for k in keys_to_del: del result[f_name][k]
            result[f_name].update(new_dict)

        # 4. attendanceByYM
        if target_month_name in attendance_by_ym.get(str(target_year), {}):
            result['attendanceByYM'][str(target_year)][target_month_name] = attendance_by_ym[str(target_year)][target_month_name]

    else:
        # Merge de TODO EL AÑO
        result['tableData'] = [r for r in result['tableData'] if r.get('anio') != target_year]
        result['tableData'].extend(table_data)

        prefix = f'{target_year}_'
        for f_name, new_dict in [
            ('ordersBySpecialty', orders_by_specialty),
            ('ordersBySpecialist', orders_by_specialist),
            ('bySpecialty', by_specialty),
            ('bySpecialist', by_specialist),
            ('attendanceBySpecialty', attendance_by_spec),
            ('attendanceBySpecialist', attendance_by_doc)
        ]:
            keys_to_del = [k for k in result[f_name].keys() if k.startswith(prefix)]
            for k in keys_to_del: del result[f_name][k]
            result[f_name].update(new_dict)

        result['attendanceByYM'][str(target_year)] = attendance_by_ym.get(str(target_year), {})

        result['dataByYearMonth'][str(target_year)] = {}
        for mes in range(1, 13):
            mes_nombre = MESES[mes]
            cdata = citas_monthly.get((target_year, mes), {'totalHonorarios': 0, 'consultasRealizadas': 0, 'consultasPrimeraVez': 0, 'consultasControl': 0})
            odata = orders_monthly.get((target_year, mes), {'medicamentos': 0, 'laboratorios': 0, 'honorarios': 0, 'procedimientos': 0, 'ecografias': 0, 'imagenes': 0, 'total': 0})
            result['dataByYearMonth'][str(target_year)][mes_nombre] = {
                'totalHonorarios': cdata['totalHonorarios'],
                'totalLaboratorios': odata['laboratorios'],
                'totalMedicamentos': odata['medicamentos'],
                'totalConsultasRealizadas': cdata['consultasRealizadas'],
                'totalConsultasPrimeraVez': cdata['consultasPrimeraVez'],
                'totalConsultasControl': cdata['consultasControl'],
                'orders': {
                    'medicamentos': odata['medicamentos'],
                    'laboratorios': odata['laboratorios'],
                    'honorarios': odata['honorarios'],
                    'procedimientos': odata['procedimientos'],
                    'ecografias': odata['ecografias'],
                    'imagenes': odata['imagenes']
                }
            }

    # Actualizar especialistas y especialidades
    spec_names = {s['name']: s for s in result.get('specialists', [])}
    for s in specialists:
        spec_names[s['name']] = s
    result['specialists'] = sorted(list(spec_names.values()), key=lambda x: x['name'])

    all_specs = set(result.get('specialties', []))
    all_specs.update(specialties)
    result['specialties'] = sorted(list(all_specs))

    with open(out_file, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"Sincronización completada exitosamente en {out_file} en {time.time() - t0:.2f}s")
    cur.close()
    conn.close()

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Sincronizar Central de Especialistas")
    parser.add_argument('--year', default='2026', help="Año a sincronizar")
    parser.add_argument('--month', default='Todos los Meses', help="Mes a sincronizar")
    args, _ = parser.parse_known_args()

    sync_data(
        target_year=int(args.year) if str(args.year).isdigit() else 2026,
        target_month=args.month
    )
