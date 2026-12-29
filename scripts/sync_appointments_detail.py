import os
import sys
import json
import glob
import calendar
import argparse
from collections import defaultdict
import psycopg2
from dotenv import load_dotenv

load_dotenv()

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

def clean_text(s):
    if not s:
        return ''
    s = str(s).strip()
    s = s.replace('ORTOPEDIA Y TRAUMATOLOG\ufffdA', 'ORTOPEDIA Y TRAUMATOLOGÍA')
    s = s.replace('GINECOBSTETRICIA / GINECOLOG\ufffdA', 'GINECOBSTETRICIA / GINECOLOGÍA')
    s = s.replace('ANESTESIOLOG\ufffdA', 'ANESTESIOLOGÍA')
    s = s.replace('DERMATOLOG\ufffdA', 'DERMATOLOGÍA')
    s = s.replace('OFTALMOLOG\ufffdA', 'OFTALMOLOGÍA')
    s = s.replace('UROLOG\ufffdA', 'UROLOGÍA')
    s = s.replace('CARDIOLOG\ufffdA', 'CARDIOLOGÍA')
    s = s.replace('CIRUG\ufffdA', 'CIRUGÍA')
    s = s.replace('PEDIATR\ufffdA', 'PEDIATRÍA')
    s = s.replace('NEUMOLOG\ufffdA', 'NEUMOLOGÍA')
    s = s.replace('REUMATOLOG\ufffdA', 'REUMATOLOGÍA')
    s = s.replace('NEUROLOG\ufffdA', 'NEUROLOGÍA')
    s = s.replace('ONCOLOG\ufffdA', 'ONCOLOGÍA')
    s = s.replace('GASTROENTEROLOG\ufffdA', 'GASTROENTEROLOGÍA')
    s = s.replace('OTORRINOLARINGOLOG\ufffdA', 'OTORRINOLARINGOLOGÍA')
    s = s.replace('FISIATR\ufffdA', 'FISIATRÍA')
    s = s.replace('PSIQUIATR\ufffdA', 'PSIQUIATRÍA')
    s = s.replace('ENDOCRINOLOG\ufffdA', 'ENDOCRINOLOGÍA')
    s = s.replace('\ufffd', 'Ñ') if any(w in s for w in ['PATI\ufffdO', 'ZU\ufffdIGA', 'CASTA\ufffdEDA', 'PE\ufffdA', 'MU\ufffdOZ', 'IBARG\ufffdEN', 'QUI\ufffdONES', 'BA\ufffdOL']) else s
    s = s.replace('\ufffd', '')
    return s

def sync_appointments(target_year=2026, target_month='Todos los Meses', process_all=False):
    DB_HOST = os.getenv('DB_HOST', '172.21.21.37')
    DB_PORT = os.getenv('DB_PORT', '5432')
    DB_NAME = os.getenv('DB_NAME', 'icosalud_quinta')
    DB_USER = os.getenv('DB_USER', 'postgres')
    DB_PASSWORD = os.getenv('DB_PASSWORD')

    conn = psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD
    )
    conn.set_client_encoding('LATIN9')
    cur = conn.cursor()
    MESES = ['', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']

    os.makedirs('public/data/citas', exist_ok=True)
    dist_citas_dir = 'dist/data/citas'
    if os.path.exists('dist/data') and not os.path.exists(dist_citas_dir):
        os.makedirs(dist_citas_dir, exist_ok=True)

    m_clean = (str(target_month) or '').strip().capitalize()
    target_month_num = None
    target_month_name = 'Todos los Meses'

    if m_clean in MESES and m_clean:
        target_month_num = MESES.index(m_clean)
        target_month_name = m_clean
    elif m_clean.isdigit() and 1 <= int(m_clean) <= 12:
        target_month_num = int(m_clean)
        target_month_name = MESES[target_month_num]

    if process_all:
        years_to_process = [2026, 2025, 2024]
    else:
        years_to_process = [target_year]

    for yr in years_to_process:
        if target_month_num is not None:
            last_day = calendar.monthrange(yr, target_month_num)[1]
            start_date = f"{yr}-{target_month_num:02d}-01 00:00:00"
            end_date = f"{yr}-{target_month_num:02d}-{last_day:02d} 23:59:59"
            filter_label = f"{target_month_name} {yr}"
        else:
            start_date = f"{yr}-01-01 00:00:00"
            end_date = f"{yr}-12-31 23:59:59"
            filter_label = f"todo {yr}"

        print(f'Procesando detalle ({filter_label}): extrayendo órdenes completas...')
        cur.execute(f'''
        SELECT 
            fd.registro,
            EXTRACT(month FROM fe.fecha_formula)::int as mes,
            TO_CHAR(fe.fecha_formula, 'YYYY-MM-DD HH24:MI') as fecha,
            c.concepto,
            fd.servicio as codigo,
            COALESCE(TRIM(s.descripcion), fd.servicio) as descripcion,
            fd.cantidad,
            fd.frecuencia,
            fd.observacion,
            COALESCE(TRIM(t.nombre), TRIM(us.nombre), 'MEDICO ESPECIALISTA') as medico,
            COALESCE(TRIM(esp.descripcion), TRIM(us.especialidad), 'MEDICINA GENERAL') as especialidad,
            r.historia,
            COALESCE(p.cedula, '') as cedula,
            TRIM(COALESCE(p.nombre,'') || ' ' || COALESCE(p.nombre2,'') || ' ' || COALESCE(p.primer_apellido,'') || ' ' || COALESCE(p.segundo_apellido,'')) as paciente,
            DATE_PART('year', AGE(fe.fecha_formula, p.fecha_nacimiento))::int as edad
        FROM formula_detalle fd
        JOIN formula_encabezado fe ON fd.registro = fe.registro AND fd.formula = fe.formula
        JOIN concepto c ON fd.concepto = c.concepto
        JOIN registro r ON fd.registro = r.registro
        JOIN unidad_servicio u ON r.unidad_servicio = u.unidad_servicio
        LEFT JOIN paciente p ON r.historia = p.historia
        LEFT JOIN usuario us ON fe.usuario = us.usuario
        LEFT JOIN tercero t ON t.tercero = COALESCE(fe.medico, us.tercero_citas, us.medico, us.documento, fe.usuario)
        LEFT JOIN especialidad esp ON COALESCE(t.especialidad, us.especialidad) = esp.especialidad
        LEFT JOIN servicio s ON fd.servicio = s.servicio AND fd.concepto = s.concepto
        WHERE fe.ind_aprobada = 'S'
          AND fe.fecha_formula >= '{start_date}' AND fe.fecha_formula <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
          AND u.unidad_servicio IN ('11','16','21')
          AND c.concepto IN ('MEDI', 'LABO', 'HONO', 'PRQX', 'ECOG', 'IMAG', 'TOMO', 'RMAG', 'CARD', 'OTDX')
        ORDER BY fd.registro;
        ''')
        formula_rows = cur.fetchall()

        all_formula_orders = []
        orders_by_reg = defaultdict(list)

        for idx, (reg, mes_num, fecha, conc, cod, desc, cant, freq, obs, medico, esp, hist, ced, pac, edad) in enumerate(formula_rows):
            reg_str = str(reg).strip()
            
            if conc == 'MEDI':
                grupo = 'Medicamentos'
            elif conc == 'LABO':
                grupo = 'Laboratorio Clínico'
            elif conc == 'HONO':
                grupo = 'Honorarios Médicos'
            elif conc == 'PRQX':
                grupo = 'Procedimientos Quirúrgicos'
            elif conc == 'ECOG':
                grupo = 'Ecografías'
            elif conc in ('IMAG', 'TOMO', 'RMAG', 'CARD', 'OTDX'):
                grupo = 'Imágenes Diagnósticas'
            else:
                continue

            order_item = {
                'ord_id': idx,
                'reg': reg_str,
                'mes': mes_num,
                'fecha': fecha,
                'g': grupo,
                'c': conc,
                'cod': str(cod).strip(),
                'd': clean_text(desc),
                'cant': float(cant) if cant is not None else 1,
                'fr': clean_text(freq) if freq else '',
                'obs': clean_text(obs) if obs else '',
                'medico': clean_text(medico),
                'esp': clean_text(esp),
                'cedula': clean_text(ced),
                'paciente': clean_text(pac) if pac else f'HISTORIA {hist}',
                'edad': edad if (edad and 0 < edad < 120) else None
            }
            all_formula_orders.append(order_item)
            orders_by_reg[reg_str].append(order_item)

        print(f'{filter_label}: {len(all_formula_orders)} órdenes procesadas de {len(orders_by_reg)} registros.')

        print(f'Procesando detalle ({filter_label}): extrayendo citas de especialistas...')
        cur.execute(f'''
        SELECT 
            EXTRACT(month FROM c.fecha_hora)::int as mes,
            TRIM(t.nombre) as especialista,
            COALESCE(TRIM(e.descripcion), 'MEDICINA GENERAL') as especialidad,
            TO_CHAR(c.fecha_hora, 'YYYY-MM-DD HH24:MI') as fecha,
            COALESCE(c.cedula, c.historia, '') as cedula,
            TRIM(COALESCE(c.nombre, '')) as paciente,
            COALESCE(c.edad::int, 0) as edad,
            COALESCE(c.servicio, '') as cups,
            COALESCE(TRIM(s.descripcion), c.servicio, '') as servicio,
            CASE 
                WHEN s.descripcion ILIKE '%PRIMERA VEZ%' OR c.servicio LIKE '8902%' OR c.ind_primera_vez = 'S' THEN '1ra Vez'
                WHEN s.descripcion ILIKE '%CONTROL%' OR c.servicio LIKE '8903%' THEN 'Control'
                ELSE 'Consulta / Otro'
            END as tipo,
            COALESCE(c.ind_cumplida, 'N') as cumplida,
            (SELECT r.registro 
             FROM registro r 
             WHERE r.historia = c.historia 
               AND date(r.fecha_ingreso) = date(c.fecha_hora) 
             LIMIT 1) as registro
        FROM cita c
        JOIN tercero t ON t.tercero = c.tercero
        LEFT JOIN especialidad e ON e.especialidad = COALESCE(c.especialidad, t.especialidad)
        LEFT JOIN servicio s ON s.servicio = c.servicio AND s.concepto = c.concepto
        WHERE c.concepto = 'HONO' AND c.estado = 'A' AND t.tercero NOT IN ('55555')
          AND c.fecha_hora >= '{start_date}' AND c.fecha_hora <= LEAST('{end_date}'::timestamp, CURRENT_TIMESTAMP)
        ORDER BY c.fecha_hora ASC;
        ''')
        cita_rows = cur.fetchall()

        by_month_doc = defaultdict(lambda: defaultdict(list))
        seen_keys = set()
        attached_order_ids = set()
        saved_count = 0

        for mes, doc, esp, fecha, ced, pac, edad, cups, serv, tipo, cumplida, reg in cita_rows:
            clean_ced = clean_text(ced)
            clean_cups = clean_text(cups)
            reg_str = str(reg).strip() if reg else ''

            ord_list = []
            if reg_str in orders_by_reg:
                for o in orders_by_reg[reg_str]:
                    if o['ord_id'] not in attached_order_ids:
                        ord_list.append({
                            'g': o['g'],
                            'c': o['c'],
                            'cod': o['cod'],
                            'd': o['d'],
                            'cant': o['cant'],
                            'fr': o['fr'],
                            'obs': o['obs']
                        })
                        attached_order_ids.add(o['ord_id'])

            if not ord_list and reg_str.isdigit():
                reg_minus_1 = str(int(reg_str) - 1)
                if reg_minus_1 in orders_by_reg:
                    for o in orders_by_reg[reg_minus_1]:
                        if o['ord_id'] not in attached_order_ids:
                            ord_list.append({
                                'g': o['g'],
                                'c': o['c'],
                                'cod': o['cod'],
                                'd': o['d'],
                                'cant': o['cant'],
                                'fr': o['fr'],
                                'obs': o['obs']
                            })
                            attached_order_ids.add(o['ord_id'])

            dup_key = (doc, mes, fecha, clean_ced, clean_cups, tipo, cumplida, reg_str)
            if dup_key in seen_keys:
                continue
            seen_keys.add(dup_key)

            mes_nom = MESES[mes]
            by_month_doc[mes_nom][doc].append({
                'f': fecha,
                'c': clean_ced,
                'p': clean_text(pac),
                'edad': edad if (edad and 0 < edad < 120) else None,
                'reg': reg_str,
                'diag': 'Consulta Médica Especializada',
                'dx': '',
                'esp': doc,
                'espNom': clean_text(esp),
                'cups': clean_cups,
                's': clean_text(serv),
                't': tipo,
                'r': cumplida,
                'ord': ord_list
            })
            saved_count += 1

        for o in all_formula_orders:
            if o['ord_id'] not in attached_order_ids:
                mes_nom = MESES[o['mes']]
                doc = o['medico'] or 'MEDICO ESPECIALISTA'
                by_month_doc[mes_nom][doc].append({
                    'f': o['fecha'],
                    'c': o['cedula'] or 'S/D',
                    'p': o['paciente'] or 'PACIENTE AMBULATORIO',
                    'edad': o['edad'],
                    'reg': o['reg'],
                    'diag': 'Prescripción Ambulatoria',
                    'dx': '',
                    'esp': doc,
                    'espNom': clean_text(o['esp']),
                    'cups': o['cod'],
                    's': o['d'],
                    't': 'Orden Médica',
                    'r': 'S',
                    'ord': [{
                        'g': o['g'],
                        'c': o['c'],
                        'cod': o['cod'],
                        'd': o['d'],
                        'cant': o['cant'],
                        'fr': o['fr'],
                        'obs': o['obs']
                    }]
                })
                attached_order_ids.add(o['ord_id'])

        final_by_month_doc = {}
        for mes_nom, doc_map in by_month_doc.items():
            final_by_month_doc[mes_nom] = {}
            for doc, citas in doc_map.items():
                citas_sorted = sorted(citas, key=lambda x: x['f'], reverse=True)
                final_by_month_doc[mes_nom][doc] = citas_sorted

        # Guardar únicamente los meses procesados
        months_to_save = [target_month_name] if target_month_num is not None else list(final_by_month_doc.keys())
        for mes_nom in months_to_save:
            doc_dict = final_by_month_doc.get(mes_nom, {})
            out_file = f'public/data/citas/{yr}_{mes_nom}.json'
            with open(out_file, 'w', encoding='utf-8') as mf:
                json.dump(doc_dict, mf, ensure_ascii=False)
            if os.path.exists(dist_citas_dir):
                with open(f'{dist_citas_dir}/{yr}_{mes_nom}.json', 'w', encoding='utf-8') as mf:
                    json.dump(doc_dict, mf, ensure_ascii=False)
            print(f'      [OK] {out_file} guardado.')

        # Sincronizar órdenes directamente en centralEspecialistasData.json
        if os.path.exists('src/data/centralEspecialistasData.json'):
            try:
                with open('src/data/centralEspecialistasData.json', 'r', encoding='utf-8') as fp:
                    ce_json = json.load(fp)

                yr_str = str(yr)
                if 'dataByYearMonth' in ce_json and yr_str in ce_json['dataByYearMonth']:
                    for mes_nom in months_to_save:
                        doc_dict = final_by_month_doc.get(mes_nom, {})
                        m_orders = {
                            'medicamentos': 0, 'laboratorios': 0, 'honorarios': 0,
                            'procedimientos': 0, 'ecografias': 0, 'imagenes': 0
                        }
                        for doc, clist in doc_dict.items():
                            for c in clist:
                                for o in c.get('ord', []):
                                    g = o.get('g', '')
                                    if g == 'Medicamentos': m_orders['medicamentos'] += 1
                                    elif g == 'Laboratorio Clínico': m_orders['laboratorios'] += 1
                                    elif g == 'Honorarios Médicos': m_orders['honorarios'] += 1
                                    elif g == 'Procedimientos Quirúrgicos': m_orders['procedimientos'] += 1
                                    elif g == 'Ecografías': m_orders['ecografias'] += 1
                                    elif g == 'Imágenes Diagnósticas': m_orders['imagenes'] += 1

                        if mes_nom in ce_json['dataByYearMonth'][yr_str]:
                            ce_json['dataByYearMonth'][yr_str][mes_nom]['orders'] = m_orders
                            ce_json['dataByYearMonth'][yr_str][mes_nom]['totalLaboratorios'] = m_orders['laboratorios']
                            ce_json['dataByYearMonth'][yr_str][mes_nom]['totalMedicamentos'] = m_orders['medicamentos']

                with open('src/data/centralEspecialistasData.json', 'w', encoding='utf-8') as fp:
                    json.dump(ce_json, fp, ensure_ascii=False, indent=2)
                print(f"      [OK] centralEspecialistasData.json órdenes sincronizadas para {filter_label}.")
            except Exception as ex:
                print(f"      [AVISO] No se pudo sincronizar centralEspecialistasData.json: {ex}")

        print(f'Completado {filter_label} exitosamente.')

    cur.close()
    conn.close()

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Sincronizar detalle de citas y órdenes")
    parser.add_argument('--year', default='2026', help="Año a procesar")
    parser.add_argument('--month', default='Todos los Meses', help="Mes a procesar")
    parser.add_argument('--all', action='store_true', help="Procesar todos los años")
    args, _ = parser.parse_known_args()

    sync_appointments(
        target_year=int(args.year) if str(args.year).isdigit() else 2026,
        target_month=args.month,
        process_all=args.all
    )
