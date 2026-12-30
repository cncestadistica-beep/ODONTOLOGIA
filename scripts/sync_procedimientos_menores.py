"""
Script de sincronización de Procedimientos Menores desde PostgreSQL.
Lee y ejecuta la consulta EXACTA directamente desde el archivo Quirofanos-V3-juan.sql,
procesa los procedimientos quirúrgicos y menores, y genera src/data/procedimientosMenoresData.json
y procedimientos_menores_2026.csv para mantener la información siempre actualizada.
Soporta filtrado por mes y año para actualizaciones ultrarrápidas bajo demanda.
"""

import os
import sys
import json
import time
import re
import calendar
import argparse
import psycopg2
from dotenv import load_dotenv

load_dotenv()

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

DB_HOST = os.getenv('DB_HOST', '172.21.21.37')
DB_PORT = os.getenv('DB_PORT', '5432')
DB_NAME = os.getenv('DB_NAME', 'icosalud_quinta')
DB_USER = os.getenv('DB_USER', 'postgres')
DB_PASSWORD = os.getenv('DB_PASSWORD')

MONTH_NAMES = [
    'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
    'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'
]

def sync_procedimientos_menores(target_year=2026, target_month='Todos los Meses'):
    t0 = time.time()
    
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

    print("=" * 70)
    print(f"SINCRONIZANDO PROCEDIMIENTOS MENORES: {filter_label.upper()}")
    print(f"Rango de fechas: {start_date} a {end_date}")
    print(f"Conectando a {DB_HOST}:{DB_PORT}/{DB_NAME}...")
    print("=" * 70)

    sql_file = 'Quirofanos-V3-juan.sql'
    if not os.path.exists(sql_file):
        raise FileNotFoundError(f"No se encontró el archivo SQL en el repositorio: {sql_file}")

    with open(sql_file, 'r', encoding='utf-8-sig', errors='ignore') as f:
        query = f.read()

    # Inyectar rango de fechas filtrado dinámico
    date_clause = f"cx_cirugia.fecha >= '{start_date}' and cx_cirugia.fecha <= '{end_date}' and cx_cirugia.fecha <= CURRENT_TIMESTAMP"
    query_filtered = re.sub(
        r"cx_cirugia\.fecha\s+between\s+['\d/:\s]+\s+and\s+CURRENT_TIMESTAMP",
        date_clause,
        query,
        flags=re.IGNORECASE
    )

    conn = psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
    )
    cur = conn.cursor()

    print(f"1/4. Ejecutando Quirofanos-V3-juan.sql para {filter_label}...")
    cur.execute(query_filtered)
    rows = cur.fetchall()
    desc = cur.description
    col_map = {d[0].lower(): idx for idx, d in enumerate(desc)}
    print(f"   ✓ {len(rows)} cirugías obtenidas para {filter_label} en {time.time() - t0:.2f}s.")

    # Data structures for newly extracted data
    years_set = set([target_year])
    specialists_map = {}
    specialties_set = set()
    procedures_map = {}
    table_data_map = {}
    data_by_ym = {}
    by_specialist = {}
    by_specialty = {}

    total_procedures_extracted = 0

    for r in rows:
        fecha = r[col_map['fecha']] if 'fecha' in col_map else None
        if not fecha:
            continue

        anio = fecha.year if hasattr(fecha, 'year') else int(str(fecha)[:4])
        mes_num = fecha.month if hasattr(fecha, 'month') else 1
        mes_nombre = MONTH_NAMES[mes_num - 1]
        anio_str = str(anio)
        years_set.add(anio)

        cedula = str(r[col_map['cedula']] or '').strip() if 'cedula' in col_map else ''
        doc_cirujano = str(r[col_map['doc_cirujano']] or 'S/D').strip() if 'doc_cirujano' in col_map else 'S/D'
        cirujano = str(r[col_map['cirujano']] or 'SIN CIRUJANO').strip() if 'cirujano' in col_map else 'SIN CIRUJANO'
        especialidad = str(r[col_map['espec']] or 'CIRUGIA GENERAL').strip() if 'espec' in col_map else 'CIRUGIA GENERAL'

        for i in range(1, 6):
            c_col = f'cups{i}'
            q_col = f'qx{i}'
            if c_col not in col_map or q_col not in col_map:
                continue

            codigo = str(r[col_map[c_col]] or '').strip()
            procedimiento = str(r[col_map[q_col]] or '').strip()

            if not codigo and not procedimiento:
                continue
            if not procedimiento:
                procedimiento = codigo
            if not codigo:
                codigo = procedimiento

            total_procedures_extracted += 1

            specialists_map[cirujano] = {
                'id': doc_cirujano,
                'name': cirujano,
                'specialty': especialidad
            }
            specialties_set.add(especialidad)

            if anio_str not in data_by_ym:
                data_by_ym[anio_str] = {}
                for m in MONTH_NAMES:
                    data_by_ym[anio_str][m] = {
                        'total': 0,
                        'pacientes': set(),
                        'especialistas': set(),
                        'especialidades': set(),
                        'procedimientos': {}
                    }

            ym = data_by_ym[anio_str][mes_nombre]
            ym['total'] += 1
            if cedula:
                ym['pacientes'].add(cedula)
            ym['especialistas'].add(cirujano)
            ym['especialidades'].add(especialidad)
            ym['procedimientos'][procedimiento] = ym['procedimientos'].get(procedimiento, 0) + 1

            doc_key = f"{anio}_{mes_num}_{cirujano}"
            if doc_key not in by_specialist:
                by_specialist[doc_key] = {'total': 0, 'procedimientos': {}, 'especialidad': especialidad}
            by_specialist[doc_key]['total'] += 1
            by_specialist[doc_key]['procedimientos'][procedimiento] = by_specialist[doc_key]['procedimientos'].get(procedimiento, 0) + 1

            spec_key = f"{anio}_{mes_num}_{especialidad}"
            if spec_key not in by_specialty:
                by_specialty[spec_key] = {'total': 0, 'procedimientos': {}}
            by_specialty[spec_key]['total'] += 1
            by_specialty[spec_key]['procedimientos'][procedimiento] = by_specialty[spec_key]['procedimientos'].get(procedimiento, 0) + 1

            if procedimiento not in procedures_map:
                procedures_map[procedimiento] = {
                    'codigo': codigo,
                    'name': procedimiento,
                    'count': 0,
                    'especialidades': set(),
                    'medicos': set()
                }
            p_obj = procedures_map[procedimiento]
            p_obj['count'] += 1
            p_obj['especialidades'].add(especialidad)
            p_obj['medicos'].add(cirujano)

            table_key = (anio, mes_nombre, mes_num, codigo, procedimiento, cirujano, especialidad)
            if table_key not in table_data_map:
                table_data_map[table_key] = {
                    'anio': anio,
                    'mes': mes_nombre,
                    'mesNum': mes_num,
                    'codigo': codigo,
                    'procedimiento': procedimiento,
                    'especialista': cirujano,
                    'especialidad': especialidad,
                    'totalProcedimientos': 0,
                    'pacientes': set()
                }
            table_data_map[table_key]['totalProcedimientos'] += 1
            if cedula:
                table_data_map[table_key]['pacientes'].add(cedula)

    # Convert new table data to list
    new_table_rows = []
    for item in table_data_map.values():
        new_table_rows.append({
            'anio': item['anio'],
            'mes': item['mes'],
            'mesNum': item['mesNum'],
            'codigo': item['codigo'],
            'procedimiento': item['procedimiento'],
            'especialista': item['especialista'],
            'especialidad': item['especialidad'],
            'totalProcedimientos': item['totalProcedimientos'],
            'pacientesUnicos': len(item['pacientes']) or item['totalProcedimientos']
        })

    # Prepare newly extracted dataByYearMonth
    new_data_by_ym = {}
    for anio_str, months_dict in data_by_ym.items():
        new_data_by_ym[anio_str] = {}
        for m_name, m_data in months_dict.items():
            top_procs = sorted(
                [{'name': k, 'count': v} for k, v in m_data['procedimientos'].items()],
                key=lambda x: x['count'],
                reverse=True
            )[:10]
            new_data_by_ym[anio_str][m_name] = {
                'total': m_data['total'],
                'totalPacientes': len(m_data['pacientes']),
                'totalEspecialistas': len(m_data['especialistas']),
                'totalEspecialidades': len(m_data['especialidades']),
                'topProcedimientos': top_procs
            }

    # 2/4. Combinar con dataset existente (Merge limpio)
    out_path = os.path.join('src', 'data', 'procedimientosMenoresData.json')
    if os.path.exists(out_path):
        try:
            with open(out_path, 'r', encoding='utf-8') as f:
                final_json = json.load(f)
        except Exception:
            final_json = {}
    else:
        final_json = {}

    if 'years' not in final_json: final_json['years'] = [target_year]
    if target_year not in final_json['years']: final_json['years'].append(target_year)
    final_json['years'].sort(reverse=True)
    final_json['months'] = MONTH_NAMES

    if 'dataByYearMonth' not in final_json: final_json['dataByYearMonth'] = {}
    if str(target_year) not in final_json['dataByYearMonth']:
        final_json['dataByYearMonth'][str(target_year)] = {
            m: {'total': 0, 'totalPacientes': 0, 'totalEspecialistas': 0, 'totalEspecialidades': 0, 'topProcedimientos': []}
            for m in MONTH_NAMES
        }

    if 'bySpecialist' not in final_json: final_json['bySpecialist'] = {}
    if 'bySpecialty' not in final_json: final_json['bySpecialty'] = {}
    if 'tableData' not in final_json: final_json['tableData'] = []

    if target_month_num is not None:
        # Actualización de UN SOLO MES
        # 1. Limpiar tableData de ese mes
        final_json['tableData'] = [
            r for r in final_json['tableData']
            if not (r.get('anio') == target_year and (r.get('mes') == target_month_name or r.get('mesNum') == target_month_num))
        ]
        # 2. Limpiar claves de ese mes en bySpecialist y bySpecialty
        doc_prefix = f"{target_year}_{target_month_num}_"
        spec_prefix = f"{target_year}_{target_month_num}_"
        final_json['bySpecialist'] = {k: v for k, v in final_json['bySpecialist'].items() if not k.startswith(doc_prefix)}
        final_json['bySpecialty'] = {k: v for k, v in final_json['bySpecialty'].items() if not k.startswith(spec_prefix)}

        # 3. Asignar nuevo mes en dataByYearMonth
        month_summary = new_data_by_ym.get(str(target_year), {}).get(target_month_name, {
            'total': 0, 'totalPacientes': 0, 'totalEspecialistas': 0, 'totalEspecialidades': 0, 'topProcedimientos': []
        })
        final_json['dataByYearMonth'][str(target_year)][target_month_name] = month_summary

        # 4. Insertar nuevas filas y claves
        final_json['tableData'].extend(new_table_rows)
        final_json['bySpecialist'].update(by_specialist)
        final_json['bySpecialty'].update(by_specialty)

    else:
        # Actualización de TODO EL AÑO
        final_json['tableData'] = [
            r for r in final_json['tableData']
            if r.get('anio') != target_year
        ]
        prefix = f"{target_year}_"
        final_json['bySpecialist'] = {k: v for k, v in final_json['bySpecialist'].items() if not k.startswith(prefix)}
        final_json['bySpecialty'] = {k: v for k, v in final_json['bySpecialty'].items() if not k.startswith(prefix)}

        final_json['dataByYearMonth'][str(target_year)] = new_data_by_ym.get(str(target_year), {
            m: {'total': 0, 'totalPacientes': 0, 'totalEspecialistas': 0, 'totalEspecialidades': 0, 'topProcedimientos': []}
            for m in MONTH_NAMES
        })

        final_json['tableData'].extend(new_table_rows)
        final_json['bySpecialist'].update(by_specialist)
        final_json['bySpecialty'].update(by_specialty)

    # Actualizar especialistas y especialidades maestros
    spec_dict = {s['name']: s for s in final_json.get('specialists', [])}
    for s in specialists_map.values():
        spec_dict[s['name']] = s
    final_json['specialists'] = sorted(list(spec_dict.values()), key=lambda x: x['name'])

    specs_set = set(final_json.get('specialties', []))
    specs_set.update(specialties_set)
    final_json['specialties'] = sorted(list(specs_set))

    # Reordenar tableData
    final_json['tableData'].sort(key=lambda x: x.get('totalProcedimientos', 0), reverse=True)

    # Top overall procedures
    all_proc_counts = {}
    for r in final_json['tableData']:
        p_name = r.get('procedimiento', '')
        if not p_name: continue
        if p_name not in all_proc_counts:
            all_proc_counts[p_name] = {'codigo': r.get('codigo', ''), 'name': p_name, 'count': 0, 'especialidades': set(), 'medicos': set()}
        all_proc_counts[p_name]['count'] += r.get('totalProcedimientos', 0)
        all_proc_counts[p_name]['especialidades'].add(r.get('especialidad', ''))
        all_proc_counts[p_name]['medicos'].add(r.get('especialista', ''))

    final_json['topProcedures'] = sorted(
        [{
            'codigo': v['codigo'],
            'name': v['name'],
            'count': v['count'],
            'especialidadesCount': len(v['especialidades']),
            'medicosCount': len(v['medicos'])
        } for v in all_proc_counts.values()],
        key=lambda x: x['count'],
        reverse=True
    )

    print(f"3/4. Guardando {out_path} ({len(final_json['tableData'])} filas consolidadas)...")
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(final_json, f, ensure_ascii=False, indent=2)

    # Export CSV
    csv_path = 'procedimientos_menores_2026.csv'
    with open(csv_path, 'w', encoding='utf-8-sig') as f:
        f.write("Año;Mes;Código CUPS;Procedimiento Menor;Especialista / Personal;Especialidad;Total Procedimientos;Pacientes Únicos\n")
        for r in final_json['tableData']:
            f.write(f"{r['anio']};{r['mes']};{r['codigo']};\"{r['procedimiento']}\";\"{r['especialista']}\";\"{r['especialidad']}\";{r['totalProcedimientos']};{r['pacientesUnicos']}\n")

    cur.close()
    conn.close()
    print("=" * 70)
    print(f"SINCRONIZACIÓN DE {filter_label.upper()} COMPLETADA EN {time.time() - t0:.2f}s")
    print("=" * 70)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Sincronizar Procedimientos Menores")
    parser.add_argument('--year', default='2026', help="Año a sincronizar (ej: 2026)")
    parser.add_argument('--month', default='Todos los Meses', help="Mes a sincronizar (ej: Octubre o 10)")
    args, _ = parser.parse_known_args()

    sync_procedimientos_menores(target_year=int(args.year), target_month=args.month)
