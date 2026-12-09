"""Repite los ensayos de EMP para ocho materias comunes con reglas curriculares."""

import argparse
from collections import defaultdict
from itertools import product
from math import ceil
from pathlib import Path

from ampliar_pruebas_tesis import CAPACITY, SLOTS
from analizar_facultad_emprendimiento import prepare
from entrenar_EMP_con_anios_simulados import main as entrenar
from prepare_synthetic_development import SEED, cp_model, np, pd, stable_effect
from regenerar_sinteticos_emprendimiento import simulation_base


SUBJECTS = {
    "Matemática I": {"MATEMATICAS I", "MATEMATICA I"},
    "Matemática II": {"MATEMATICAS II", "MATEMATICA II"},
    "Análisis Estadístico I": {"ANALISIS ESTADISTICO I", "ANALISIS ESTADISTICO"},
    "Gestión Contable": {"GESTION CONTABLE"},
    "Gestión de Costos": {"GESTION DE COSTOS"},
    "Ingeniería Económica": {"INGENIERIA ECONOMICA", "ING. ECONOMICA"},
    "Gestión por Procesos": {"GESTION POR PROCESOS"},
    "Administración Estratégica": {"ADMINISTRACION ESTRATEGICA"},
}
CAREERS = ("Administración de Empresas", "Economía", "Comercio Exterior", "Negocios Digitales", "Finanzas")
PREREQUISITES = {
    "Matemática II": "Matemática I",
    "Gestión de Costos": "Gestión Contable",
    "Ingeniería Económica": "Gestión de Costos",
}
FIRST_LINE = {"Matemática I", "Gestión Contable"}
STRATEGY = "Administración Estratégica"
CANDIDATE_SLOTS = 7


def save(output, name, rows, columns=None):
    pd.DataFrame(rows, columns=columns).to_csv(output / f"{name}.csv", index=False, sep=";", encoding="utf-8-sig")


def curriculum():
    return [{"carrera": career, "materia": subject, "primera_linea": "Sí" if subject in FIRST_LINE else "",
             "prerrequisito": PREREQUISITES.get(subject, ""),
             "estados_aceptados": "Aprobada u homologada" if subject in PREREQUISITES else "",
             "franja_obligatoria": SLOTS[0] if subject == STRATEGY else ""}
            for career, subject in product(CAREERS, SUBJECTS)]


def synthetic_requests(demand, pending):
    """Split each common total across five careers and pair first-line requests."""
    requests = []
    eligible = defaultdict(list)
    for subject, total in demand.items():
        prerequisite = PREREQUISITES.get(subject, "")
        for index in range(total):
            career = CAREERS[index % len(CAREERS)]
            cohort = "Primera línea" if subject in FIRST_LINE else subject
            student = (career, cohort, index // len(CAREERS) + 1)
            state = "No aplica"
            if prerequisite:
                state = "Pendiente" if pending and index % 11 == 0 else (
                    "Homologada" if index % 11 == 1 else "Aprobada")
            request = {"carrera": career, "cohorte": cohort, "estudiante_simulado": student[2], "materia": subject,
                       "prerrequisito": prerequisite, "estado_prerrequisito": state,
                       "elegible": state != "Pendiente", "franja_asignada": "", "docente_asignado": ""}
            requests.append(request)
            if request["elegible"]:
                eligible[student].append(request)
    return requests, eligible


def plan(demand, candidates, availability, pending=False, *, capacities=None, synthetic_students=True,
         availability_by_subject=False, slot_labels=SLOTS, overlapping_slots=(), strategy_slot=0,
         individual_requests=None):
    if synthetic_students:
        if individual_requests is None:
            requests, students = synthetic_requests(demand, pending)
        else:
            requests = individual_requests
            students = defaultdict(list)
            for request in requests:
                if request["elegible"]:
                    students[request["id_estudiante_simulado"]].append(request)
        eligible = dict.fromkeys(demand, 0)
        for request in requests:
            if request["elegible"]:
                eligible[request["materia"]] += 1
    else:
        requests, students, eligible = [], {}, demand
    if capacities is None:
        capacities = dict.fromkeys(demand, CAPACITY)
    model = cp_model.CpModel()
    per_teacher = defaultdict(list)
    per_teacher_slot = defaultdict(list)
    offerings = defaultdict(list)
    loads = defaultdict(list)
    for subject in demand:
        choices = []
        for teacher in sorted(candidates[subject]):
            teacher_slots = sorted(availability[subject, teacher]) if availability_by_subject else availability[teacher]
            for slot in teacher_slots:
                if subject == STRATEGY and slot != strategy_slot:
                    continue
                choice = model.new_bool_var(f"{subject}/{teacher}/{slot}")
                choices.append(choice)
                offerings[subject, slot].append((teacher, choice))
                per_teacher[teacher].append(choice)
                per_teacher_slot[teacher, slot].append(choice)
        model.add(sum(choices) <= ceil(eligible[subject] / capacities[subject]))
    for choices in per_teacher.values():
        model.add(sum(choices) <= 4)
    for choices in per_teacher_slot.values():
        model.add_at_most_one(choices)
    for first, second in overlapping_slots:
        for teacher in per_teacher:
            model.add_at_most_one(per_teacher_slot.get((teacher, first), []) + per_teacher_slot.get((teacher, second), []))
        for subject in demand:
            model.add_at_most_one(choice for slot in (first, second) for _, choice in offerings.get((subject, slot), []))

    groups = defaultdict(list)
    for person in students.values():
        groups[tuple(r["materia"] for r in person)].append(person)
    group_sizes = {subjects: len(people) for subjects, people in groups.items()} if synthetic_students else {
        (subject,): count for subject, count in eligible.items() if count
    }
    options = {}
    served = []
    for subjects, size in group_sizes.items():
        options[subjects] = []
        possible = [[-1, *(slot for course, slot in offerings if course == subject)] for subject in subjects]
        for slots in product(*possible):
            used = [slot for slot in slots if slot != -1]
            if len(used) != len(set(used)):
                continue
            count = model.new_int_var(0, size, f"{subjects}/{slots}")
            options[subjects].append((slots, count))
            served.append(len(used) * count)
            for subject, slot in zip(subjects, slots):
                if slot != -1:
                    loads[subject, slot].append(count)
        model.add(sum(count for _, count in options[subjects]) == size)

    all_choices = [choice for choices in per_teacher.values() for choice in choices]
    maximum_served = {}
    for subject in demand:
        offered_slots = [slot for course, slot in offerings if course == subject]
        served_subject = sum(v for slot in offered_slots for v in loads[subject, slot])
        cap = min(eligible[subject], capacities[subject] * len(offered_slots))
        maximum_served[subject] = cap
        model.add(served_subject <= cap)
    for key, choices in offerings.items():
        open_here = sum(choice for _, choice in choices)
        model.add(open_here <= 1)
        model.add(sum(loads[key]) <= capacities[key[0]] * open_here)
        model.add(sum(loads[key]) >= open_here)
    weight = len(all_choices) + 1
    objective = weight * sum(served) - sum(all_choices)
    min_sections = sum(ceil(cap / capacities[subject]) for subject, cap in maximum_served.items())
    model.add(objective <= weight * sum(maximum_served.values()) - min_sections)
    model.maximize(objective)
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = SEED
    solver.parameters.max_time_in_seconds = 15
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"CP-SAT no devolvió una asignación: {solver.status_name(status)}")

    schedule = {}
    for (subject, slot), choices in offerings.items():
        for teacher, choice in choices:
            if solver.value(choice):
                schedule[subject, slot] = {"materia": subject, "docente": teacher, "numero_franja": slot + 1,
                                           "franja": slot_labels[slot], "cupos": capacities[subject],
                                           "solicitudes_asignadas": sum(solver.value(v) for v in loads[subject, slot])}
    for subjects, people in groups.items():
        start = 0
        for slots, count in options[subjects]:
            stop = start + solver.value(count)
            for person in people[start:stop]:
                for request, slot in zip(person, slots):
                    if slot != -1:
                        entry = schedule[request["materia"], slot]
                        request["franja_asignada"] = entry["franja"]
                        request["docente_asignado"] = entry["docente"]
            start = stop

    detailed = []
    for subject in demand:
        sections = [row for (course, _), row in sorted(schedule.items()) if course == subject]
        allowed = {slot for course, slot in offerings if course == subject}
        assigned = sum(row["solicitudes_asignadas"] for row in sections)
        for number, row in enumerate(sections, 1):
            row["paralelo"] = number
        detailed.append({"materia": subject, "solicitudes_simuladas" if synthetic_students else "solicitudes_proyectadas": demand[subject], "elegibles": eligible[subject],
                         "bloqueadas_por_prerrequisito": demand[subject] - eligible[subject],
                         "paralelos_requeridos": ceil(eligible[subject] / capacities[subject]), "paralelos_abiertos": len(sections),
                         "docentes_candidatos": len(candidates[subject]), "franjas_con_docente": len(allowed),
                         "asignadas": assigned, "elegibles_sin_cupo": eligible[subject] - assigned})
    layout = {subject: index for index, subject in enumerate(demand)}
    ordered = sorted(schedule.values(), key=lambda row: (layout[row["materia"]], row["paralelo"]))
    return solver.status_name(status), ordered, detailed, requests


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrada", type=Path, required=True)
    parser.add_argument("--excel-2024-corregido", type=Path, required=True)
    parser.add_argument("--salida", type=Path, required=True)
    args = parser.parse_args(argv)

    print("[Progreso] Leyendo los Excel de Emprendimiento y la copia corregida de 2024.", flush=True)
    audit = prepare(args.entrada, corrected_2024=args.excel_2024_corregido, extraordinary_2025=True)
    names = {alias: subject for subject, aliases in SUBJECTS.items() for alias in aliases}
    audit["materia_base"] = audit.asignatura.map(names)
    selected = audit[audit.materia_base.notna()].copy()
    base = simulation_base(selected, include_projections=True)
    projection_years = set(base.loc[base.origen_objetivo.eq("PROYECCION_INSTITUCIONAL"), "anio"])
    if projection_years != {2024, 2025}:
        raise ValueError("El entrenamiento requiere proyecciones válidas de ambos años para las materias seleccionadas.")
    current = base[base.anio.eq(2026)]
    if set(current.materia_base) != set(SUBJECTS):
        raise ValueError("Faltan proyecciones de 2026 para: " + ", ".join(sorted(set(SUBJECTS) - set(current.materia_base))))
    args.salida.mkdir(parents=True, exist_ok=True)
    save(args.salida, "reglas_curriculares", curriculum())
    save(args.salida, "auditoria_materias", selected)
    coverage = selected.groupby(["anio", "materia_base", "motivo", "naturaleza_cantidad"], as_index=False).size()
    save(args.salida, "cobertura_fuentes", coverage.rename(columns={"size": "filas"}))
    candidates = {subject: set(rows.docente_id) - {""} for subject, rows in current.groupby("materia_base")}
    teachers = set().union(*candidates.values())
    availability = {teacher: sorted(range(len(SLOTS)), key=lambda slot: stable_effect(f"{SEED}|{teacher}|{slot}", 1))[:CANDIDATE_SLOTS]
                    for teacher in sorted(teachers)}
    save(args.salida, "disponibilidad_simulada", [{"docente": teacher, "franja": SLOTS[slot]}
                                                 for teacher, slots in availability.items() for slot in slots])

    summaries, schedules, details, students = [], [], [], []
    for scenario, variation, pending in (("Bajo", -0.10, False), ("Central", 0, False), ("Alto", 0.10, False),
                                          ("Central con pendientes", 0, True)):
        print(f"[Progreso] CP-SAT está resolviendo el escenario {scenario.lower()}.", flush=True)
        forecast = np.rint(current.matricula_sintetica_central * (1 + variation)).astype(int)
        demand = forecast.groupby(current.materia_base).sum().reindex(SUBJECTS).to_dict()
        status, schedule, detail, requests = plan(demand, candidates, availability, pending)
        count = lambda key: sum(row[key] for row in detail)
        missing = count("elegibles_sin_cupo")
        summaries.append({"escenario": scenario, "estado_solver": status,
                          "cobertura_elegibles": "Completa" if not missing else "Parcial",
                          "solicitudes_simuladas": count("solicitudes_simuladas"), "elegibles": count("elegibles"),
                          "bloqueadas_por_prerrequisito": count("bloqueadas_por_prerrequisito"),
                          "paralelos_requeridos": count("paralelos_requeridos"), "paralelos_abiertos": len(schedule),
                          "asignadas": count("asignadas"), "elegibles_sin_cupo": missing})
        schedules.extend({"escenario": scenario, **row} for row in schedule)
        details.extend({"escenario": scenario, **row} for row in detail)
        students.extend({"escenario": scenario, **row} for row in requests)
    columns = ["escenario", "materia", "paralelo", "docente", "numero_franja", "franja", "cupos", "solicitudes_asignadas"]
    save(args.salida, "horario_resultante", schedules, columns)
    save(args.salida, "demanda_y_cobertura_por_materia", details)
    save(args.salida, "solicitudes_sinteticas_por_carrera", students)
    save(args.salida, "resumen_escenarios", summaries)
    (args.salida / "alcance_del_ensayo.txt").write_text(
        "Ensayo de ocho materias de tronco común de Emprendimiento, Negocios y Economía\n\n"
        "Los prerrequisitos se aplicaron por igual a las cinco carreras indicadas. "
        "Aprobada y homologada habilitan la solicitud. Las cadenas se verifican por antecedente inmediato. "
        "Matemática I y Gestión Contable se agruparon en primera línea para comprobar cruces.\n\n"
        "La demanda de cada asignatura se repartió entre las cinco carreras de forma equilibrada a partir de un solo total de tronco común. "
        "Las solicitudes y los estados académicos son sintéticos. Solo las materias de primera línea se vincularon a los mismos estudiantes. "
        "Los tres escenarios de demanda simulan prerrequisitos ya cumplidos. El escenario central con pendientes prueba su bloqueo.\n\n"
        f"Se usó Análisis Estadístico I y se interpretó la primera franja como {SLOTS[0]}. "
        "Gestión de Costos se agrupó por nombre y se conservaron en auditoría los dos códigos hallados en el Excel. "
        "Los docentes candidatos provienen de los registros de 2026 y su disponibilidad es simulada. El modelo no asigna aulas.\n\n"
        "CP-SAT maximiza las solicitudes elegibles que puede asignar y, con la misma cobertura, minimiza los paralelos abiertos. "
        "El estado del solucionador corresponde a ese objetivo. La columna cobertura_elegibles indica si todas las solicitudes obtuvieron cupo.\n\n"
        "El horario usa la demanda sintética derivada de las proyecciones de 2026. La carpeta Prediccion compara el entrenamiento "
        "con matrícula observada de 2023 y cohortes sintéticas de 2016 a 2022 frente al que agrega las proyecciones institucionales "
        "de 2024 y 2025. Se usó la hoja EMP corregida de 2024. El periodo de 2025 se trató como extraordinario según la confirmación "
        "para este ensayo y el rótulo original de cada fila se conserva en la auditoría. Ambas corridas usan los mismos objetivos "
        "simulados de 2026.\n",
        encoding="utf-8-sig",
    )
    print(pd.DataFrame(summaries).to_string(index=False))

    # Match subject names across years, keeping code discrepancies visible in the audit.
    prediction_base = base.assign(clave_materia=base.materia_base).drop(columns="docente_id")
    path = args.salida / "base_ocho_materias.csv"
    prediction_base.to_csv(path, index=False, sep=";", encoding="utf-8-sig")
    print("[Progreso] Entrenando los modelos y comparando las predicciones de 2026.", flush=True)
    entrenar(["--agregar-proyecciones-2024-2025", "--entrada", str(path), "--salida", str(args.salida / "Prediccion")])
    observed = set(base.loc[base.anio.eq(2023), "materia_base"])
    predictions = pd.read_csv(args.salida / "Prediccion" / "predicciones_EMP_2026.csv", sep=";")
    predictions["historial_observado"] = predictions.asignatura.map(names).isin(observed)
    metrics = []
    for column in predictions.filter(regex=r" \| (Original|Ampliado)$"):
        model, run = column.rsplit(" | ", 1)
        for known, group in predictions.groupby("historial_observado"):
            error = group[column] - group.objetivo_prototipo
            metrics.append({"modelo": model, "corrida": run, "historial_observado": known, "filas_prueba": len(group),
                            "mae": error.abs().mean(), "rmse": np.sqrt(error.pow(2).mean())})
    save(args.salida / "Prediccion", "metricas_por_cobertura_historica", metrics)
    print("Materias sin matrícula observada de 2023:", ", ".join(sorted(set(SUBJECTS) - observed)))


if __name__ == "__main__":
    main()
