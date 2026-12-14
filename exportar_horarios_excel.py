"""Convierte los resultados de planificación en el libro que abre la interfaz."""

import csv
from collections import Counter
from pathlib import Path
import re
from tempfile import TemporaryDirectory

RESULT_NAME = "Horario_resultante.xlsx"


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=";"))


def number(value):
    return int(float(value)) if value not in (None, "") else None


def time_key(label):
    match = re.search(r"\d{1,2}:\d{2}", label)
    if match is None:
        return (99, 99, label)
    hour, minute = map(int, match.group().split(":"))
    return (hour, minute, label)


def collect(output):
    from ampliar_pruebas_tesis import CAPACITY

    schedule_path = output / "horario_resultante.csv"
    if not schedule_path.is_file():
        schedule_path = output / "horarios_factibles.csv"
    summary_path = next((output / name for name in ("resumen_periodo.csv", "resumen_2026.csv", "resumen_escenarios.csv",
                                                    "escenarios_CP_SAT.csv") if (output / name).is_file()), None)
    if summary_path is None:
        raise FileNotFoundError("Falta el resumen de planificación para crear el Excel.")
    raw_summary = read_rows(summary_path)
    aliases_path = output / "escenarios_bajo_central_alto.csv"
    names = {row["escenario"]: row["nivel"] for row in read_rows(aliases_path)} if aliases_path.is_file() else {}
    cases = []
    for row in raw_summary:
        code = row.get("escenario") or row.get("periodo") or "Central"
        label = names.get(code, code)
        cases.append({"code": code, "name": label, "year": number(row.get("anio")) or 2026,
                      "demand": number(row.get("solicitudes_simuladas") or row.get("solicitudes_proyectadas") or row.get("demanda_sintetica")),
                      "assigned": number(row.get("asignadas")), "pending": number(row.get("elegibles_sin_cupo") or row.get("pendientes")),
                      "blocked": number(row.get("bloqueadas_por_prerrequisito")),
                      "sections": number(row.get("paralelos_abiertos") or row.get("paralelos") or row.get("paralelos_asignados")),
                      "required": number(row.get("paralelos_requeridos")), "status": row.get("estado_solver") or row["estado"]})
    order = {row["code"]: i for i, row in enumerate(cases)}
    default_case = cases[0]["code"]
    ordered = sorted(read_rows(schedule_path), key=lambda row: (order.get(row.get("escenario") or default_case, len(order)),
                                                               time_key(row["franja"]), row.get("materia") or row["clave_materia"]))
    running = Counter()
    schedule = []
    for row in ordered:
        code = row.get("escenario") or default_case
        subject = row.get("materia") or row["clave_materia"].split(" | ", 1)[-1]
        running[code, subject] += 1
        slot = row["franja"].replace("L-MI ", "Lunes y miércoles ").replace("M-J ", "Martes y jueves ")
        schedule.append([names.get(code, code), slot, subject, number(row.get("paralelo")) or running[code, subject],
                         row["docente"], number(row.get("cupos")) or CAPACITY, number(row.get("solicitudes_asignadas"))])

    details_path = output / "demanda_y_cobertura_por_materia.csv"
    details = []
    if details_path.is_file():
        sections_required = Counter()
        for row in read_rows(details_path):
            code = row.get("escenario") or default_case
            sections_required[code] += number(row["paralelos_requeridos"])
            details.append([names.get(code, code), row["materia"], number(row.get("solicitudes_simuladas") or row.get("solicitudes_proyectadas")),
                            number(row["bloqueadas_por_prerrequisito"]), number(row["elegibles"]), number(row["asignadas"]),
                            number(row["elegibles_sin_cupo"]), number(row["paralelos_abiertos"])])
        for case in cases:
            if case["required"] is None:
                case["required"] = sections_required[case["code"]]
    return {"cases": cases, "schedule": schedule, "details": details}


def export(output):
    data = collect(output)
    with TemporaryDirectory(dir=output, prefix=".horarios_") as folder:
        target = Path(folder) / RESULT_NAME
        write_workbook(target, data)
        target.replace(output / RESULT_NAME)


def write_workbook(path, data):
    import xlsxwriter

    cases = data["cases"]
    with xlsxwriter.Workbook(path, {"strings_to_formulas": False, "strings_to_urls": False}) as book:
        title_format = book.add_format({"font_size": 17, "bold": True, "font_color": "#233B50", "bottom": 1,
                                       "bottom_color": "#AFC8D7"})
        header = book.add_format({"bg_color": "#233B50", "font_color": "#FFFFFF", "bold": True, "align": "center"})
        band = book.add_format({"bg_color": "#EAF3F8"})
        warning = book.add_format({"bg_color": "#FFF2DB"})

        def sheet(name, title, widths, headers, rows):
            tab = book.add_worksheet(name)
            tab.hide_gridlines(2)
            tab.set_landscape()
            tab.fit_to_pages(1, 0)
            tab.set_column(0, 0, 2.0)
            for column, width in enumerate(widths, 1):
                tab.set_column(column, column, width)
            tab.merge_range(1, 1, 1, len(headers), title, title_format)
            tab.freeze_panes(5, 0)
            if rows:
                tab.add_table(4, 1, 4 + len(rows), len(headers), {"data": rows, "style": "Table Style Light 9",
                              "banded_rows": False, "columns": [{"header": value, "header_format": header} for value in headers]})
            else:
                tab.write_row(4, 1, headers, header)
                tab.write(5, 1, "Esta corrida no generó paralelos asignados.")
            tab.repeat_rows(0, 4)
            return tab

        rows = [[case[key] for key in ("name", "demand", "assigned", "pending", "blocked", "required", "sections", "status")] for case in cases]
        summary = sheet("Resumen", f"Planificación académica {cases[0]['year']}", [28, 13, 14, 14, 27, 22, 19, 18],
                        ["Periodo o escenario", "Demanda", "Asignadas", "Sin cupo", "Prerrequisito pendiente",
                         "Paralelos requeridos", "Paralelos abiertos", "Estado CP-SAT"], rows)
        summary.conditional_format(5, 4, 4 + len(rows), 5, {"type": "cell", "criteria": ">", "value": 0, "format": warning})
        summary.write(6 + len(rows), 1, "Sin cupo cuenta las solicitudes elegibles que quedaron sin asignar.")
        summary.write(7 + len(rows), 1, "Una celda vacía indica que el ensayo no calculó ese dato.")
        schedule = data["schedule"]
        calendar = sheet("Horarios", "Horarios por franja", [28, 38, 45, 13, 35, 12, 15],
                         ["Periodo o escenario", "Franja horaria", "Materia", "Paralelo", "Docente", "Cupos", "Asignadas"], schedule)
        previous = None
        shaded = False
        for i, row in enumerate(schedule, 5):
            if row[:2] != previous:
                shaded = not shaded
                previous = row[:2]
            if shaded:
                calendar.write_row(i, 1, row, band)
        if data["details"]:
            coverage = sheet("Por materia", "Cobertura por materia", [28, 38, 13, 27, 14, 14, 14, 14],
                             ["Periodo o escenario", "Materia", "Demanda", "Prerrequisito pendiente", "Elegibles", "Asignadas",
                              "Sin cupo", "Paralelos"], data["details"])
            coverage.conditional_format(5, 7, 4 + len(data["details"]), 7,
                                        {"type": "cell", "criteria": ">", "value": 0, "format": warning})


def create_template(path):
    import xlsxwriter

    from planificar_materias_base_EMP import SUBJECTS

    path.parent.mkdir(parents=True, exist_ok=True)
    with xlsxwriter.Workbook(path) as book:
        tab = book.add_worksheet("EMP")
        title = book.add_format({"bold": True, "font_size": 16, "font_color": "#233B50"})
        header = book.add_format({"bold": True, "bg_color": "#233B50", "font_color": "#FFFFFF", "text_wrap": True})
        tab.hide_gridlines(2)
        tab.set_column("B:U", 17)
        tab.set_column("H:H", 35)
        tab.set_column("N:N", 36)
        tab.set_column("R:T", 24)
        tab.merge_range("B7:U7", "PLANIFICACIÓN ACADÉMICA", title)
        tab.merge_range("B8:U8", "PERIODO EXTRAORDINARIO", title)
        tab.set_row(10, 48)
        tab.write_row("B11", ["NOMBRE DEL PERÍODO ACADÉMICO", "ID DE PERÍODO", "FACULTAD QUE APERTURA LA MATERIA",
                               "FACULTAD DEL DOCENTE", "CARRERA (DE LA MATERIA)", "NO CÉDULA", "APELLIDOS Y NOMBRES DEL DOCENTE",
                               "DEDICACIÓN DOCENTE", "CATEGORÍA", "NIVEL", "COD MATERIA", "PAR.", "ASIGNATURA", "TIPO", "HORAS",
                               "CRED.", "NO. ESTUDIANTES PROYECTADOS", "DÍAS", "HORARIO", "AULA SOLICITADA"], header)
        for i, subject in enumerate(SUBJECTS, 11):
            tab.write(i, 1, "PAE 1")
            tab.write(i, 2, 0)
            tab.write(i, 3, "EMPRENDIMIENTO")
            tab.write(i, 5, "TRONCO COMÚN")
            tab.write(i, 10, "G-PRES")
            tab.write(i, 11, f"M-{i - 10:02}")
            tab.write(i, 12, 1)
            tab.write(i, 13, subject)
        tab.freeze_panes(11, 0)
