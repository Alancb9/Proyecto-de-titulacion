"""Planifica un año con la hoja EMP de planificación académica."""

import argparse
from collections import defaultdict
from itertools import combinations
from pathlib import Path
import re
from zipfile import BadZipFile

from ampliar_pruebas_tesis import CAPACITY
from planificar_materias_base_EMP import SUBJECTS, plan, save
from prepare_synthetic_development import find_header, header_map, load_workbook, norm


SUBJECT_LOOKUP = {norm(name): subject for subject, aliases in SUBJECTS.items() for name in (subject, *aliases)}
DAYS = dict(zip(("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO"), range(7)))
FIRST_SLOT = ((0, 2), 7 * 60, 9 * 60)


def whole_number(value, label, minimum):
    try:
        result = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{label} debe ser un número entero.") from None
    if result < minimum:
        raise ValueError(f"{label} debe ser mayor o igual a {minimum}.")
    return result


def read_slot(days, time, row):
    names = [name for name in re.split(r"\s*(?:,|/|\bY\b)\s*", norm(days)) if name]
    match = re.fullmatch(r"(\d{1,2})[:H](\d{2})\s*[-–—]\s*(\d{1,2})[:H](\d{2})", norm(time))
    if not names or any(name not in DAYS for name in names) or match is None:
        raise ValueError(f"EMP, fila {row}: usa días y horario como «Lunes y Miércoles» y «07h00 - 09h00».")
    h1, m1, h2, m2 = map(int, match.groups())
    start, end = 60 * h1 + m1, 60 * h2 + m2
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59 or start >= end:
        raise ValueError(f"EMP, fila {row}: el horario debe empezar antes de la hora de fin.")
    return tuple(sorted({DAYS[name] for name in names})), start, end


def format_slot(slot):
    days, start, end = slot
    names = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
    return " y ".join(names[day] for day in days) + f" {start//60:02}:{start%60:02}-{end//60:02}:{end%60:02}"


def read_inputs(path, period, year):
    try:
        book = load_workbook(path, read_only=True, data_only=True)
    except BadZipFile:
        raise ValueError("El archivo no es un Excel .xlsx válido.") from None
    try:
        if "EMP" not in book.sheetnames:
            raise ValueError("Falta la hoja EMP de la plantilla de planificación académica.")
        sheet = book["EMP"]
        workbook_year = sheet["B9"].value
        if workbook_year not in (None, "") and whole_number(workbook_year, "EMP, celda B9: año", 2000) != year:
            raise ValueError(f"El año de EMP (B9) es {workbook_year} y el año elegido en la interfaz es {year}.")
        header = find_header(sheet)
        fields = ("periodo", "asignatura", "estudiantes", "docente", "dias", "horario", "paralelo")
        columns = header_map(sheet, header) if header else {}
        if any(not columns.get(field) for field in fields):
            raise ValueError("EMP debe conservar los encabezados de periodo, asignatura, estudiantes proyectados, paralelo, docente, días y horario.")
        demand = dict.fromkeys(SUBJECTS, 0)
        candidates = {subject: set() for subject in SUBJECTS}
        availability = defaultdict(set)
        forecasts = {}
        periods = set()
        for row, values in enumerate(sheet.iter_rows(min_row=header + 1, values_only=True), header + 1):
            raw = {field: values[columns[field] - 1] for field in fields}
            subject = SUBJECT_LOOKUP.get(norm(raw["asignatura"]))
            if subject is None or norm(raw["periodo"]).replace(" ", "") != period.replace(" ", ""):
                continue
            periods.add(norm(raw["periodo"]))
            teacher = norm(raw["docente"])
            if teacher and teacher not in {"POR ASIGNAR", "N/A", "-"}:
                if norm(raw["dias"]) and norm(raw["horario"]) and "POR ASIGNAR" not in {norm(raw["dias"]), norm(raw["horario"])}:
                    slot = read_slot(raw["dias"], raw["horario"], row)
                    candidates[subject].add(teacher)
                    availability[subject, teacher].add(slot)
            if raw["estudiantes"] in (None, ""):
                continue
            projected = whole_number(raw["estudiantes"], f"EMP, fila {row}: estudiantes proyectados", 0)
            parallel = norm(raw["paralelo"])
            if not parallel:
                raise ValueError(f"EMP, fila {row}: indica el paralelo de la proyección.")
            key = (subject, parallel)
            if key in forecasts and forecasts[key] != projected:
                raise ValueError(f"EMP, fila {row}: dos proyecciones distintas para {subject}, paralelo {parallel}.")
            if key not in forecasts:
                forecasts[key] = projected
                demand[subject] += projected
        if not periods or not forecasts:
            raise ValueError(f"No se encontraron proyecciones de las ocho materias para el periodo «{period}» en EMP.")
        return demand, candidates, availability
    finally:
        book.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--anio", type=int, required=True)
    parser.add_argument("--periodo", required=True)
    parser.add_argument("--cupos", type=int, default=CAPACITY)
    parser.add_argument("--entrada", type=Path, required=True)
    parser.add_argument("--salida", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 2000 <= args.anio <= 9999 or args.cupos < 1 or not norm(args.periodo):
        raise ValueError("Ingresa un año de cuatro dígitos, un periodo y un cupo positivo por paralelo.")
    period = norm(args.periodo)
    print(f"[Progreso] Leyendo la demanda y disponibilidad de {period} de {args.anio} en la hoja EMP.", flush=True)
    demand, candidates, availability = read_inputs(args.entrada, period, args.anio)
    slots = [FIRST_SLOT, *sorted({slot for slots in availability.values() for slot in slots} - {FIRST_SLOT})]
    slot_ids = {slot: index for index, slot in enumerate(slots)}
    teacher_slots = {key: [slot_ids[slot] for slot in allowed] for key, allowed in availability.items()}
    overlaps = [(i, j) for (i, (days1, start1, end1)), (j, (days2, start2, end2)) in combinations(enumerate(slots), 2)
                if set(days1).intersection(days2) and start1 < end2 and start2 < end1]
    print("[Progreso] CP-SAT está asignando paralelos y comprobando los cruces docentes.", flush=True)
    status, schedule, details, _ = plan(
        demand, candidates, teacher_slots, capacities=dict.fromkeys(SUBJECTS, args.cupos), synthetic_students=False,
        availability_by_subject=True, slot_labels=[format_slot(slot) for slot in slots], overlapping_slots=overlaps,
    )
    print("[Progreso] Guardando el horario y el resumen del periodo.", flush=True)
    requested = sum(demand.values())
    assigned = sum(row["asignadas"] for row in details)
    args.salida.mkdir(parents=True, exist_ok=True)
    identity = {"anio": args.anio, "periodo": period}
    columns = ["anio", "periodo", "materia", "paralelo", "docente", "numero_franja", "franja", "cupos", "solicitudes_asignadas"]
    save(args.salida, "horario_resultante", ({**identity, **row} for row in schedule), columns)
    save(args.salida, "demanda_y_cobertura_por_materia", ({**identity, **row} for row in details))
    save(args.salida, "resumen_periodo", [{**identity, "estado_solver": status, "solicitudes_proyectadas": requested,
                                          "asignadas": assigned, "pendientes": requested - assigned, "paralelos_abiertos": len(schedule)}])
    (args.salida / "alcance_del_ensayo.txt").write_text(
        f"Planificación de {period} de {args.anio}. Entrada: {args.entrada.name}. Cupo por paralelo: {args.cupos}.\n"
        "La demanda se interpreta como proyección de estudiantes que pueden cursar cada asignatura. "
        "Los totales agregados no permiten verificar prerrequisitos o cruces individuales. La hoja EMP aporta las combinaciones "
        "de asignatura, docente, días y horario disponibles. CP-SAT impide cruces docentes, limita su carga a cuatro paralelos "
        "y reserva lunes y miércoles de 07:00 a 09:00 para Administración Estratégica.\n",
        encoding="utf-8-sig",
    )
    print(f"{period} de {args.anio}: {assigned} de {requested} solicitudes proyectadas asignadas en {len(schedule)} paralelos ({status}).")
    print(f"Solicitudes pendientes: {requested - assigned}.")


if __name__ == "__main__":
    main()
