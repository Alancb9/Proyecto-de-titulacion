"""Simula solicitudes individuales y vuelve a evaluar la oferta de seis materias de EMP."""

import argparse
from collections import defaultdict
from pathlib import Path

from ampliar_pruebas_tesis import SLOTS
from analizar_facultad_emprendimiento import prepare
from planificar_materias_base_EMP import (
    CAREERS, CANDIDATE_SLOTS, FIRST_LINE, PREREQUISITES, STRATEGY, SUBJECTS, plan, save,
)
from prepare_synthetic_development import SEED, evaluate_models, np, pd, stable_effect
from regenerar_sinteticos_emprendimiento import simulation_base


CORE = tuple(subject for subject in SUBJECTS if subject not in {"Análisis Estadístico I", "Gestión por Procesos"})
PASSED = ("Aprobada", "Homologada")
STATES = (*PASSED, "Pendiente")
REPLICATES = 5
YEARS = range(2016, 2023)
MODEL_COLUMNS = ["anio", "hoja", "periodo", "carrera", "clave_materia", "asignatura", "id_registro", "origen_objetivo", "objetivo_prototipo"]
DESKTOP_DATA = Path.home() / "Desktop/Tesis - Emprendimiento/Resultados/seis_materias_EMP"


def requests_for_section(subject, total, parallel, year, run, offset, rng):
    prerequisite = PREREQUISITES.get(subject, "")
    group = "PRIMERA-LINEA" if subject in FIRST_LINE else subject
    rows = []
    for index in range(offset, offset + total):
        state = rng.choice(STATES, p=(0.79, 0.12, 0.09)).item() if prerequisite else "No aplica"
        rows.append({"anio": year, "replica": run, "id_estudiante_simulado": f"{year}/{run}/{group}/{index+1}",
                     "carrera": CAREERS[index % len(CAREERS)], "materia": subject, "paralelo_referencia": parallel,
                     "prerrequisito": prerequisite, "estado_prerrequisito": state,
                     "elegible": not prerequisite or state in PASSED,
                     "franja_asignada": "", "docente_asignado": ""})
    return rows


def historical_cohorts(base):
    observed = base.loc[base.anio.eq(2023)]
    missing = set(CORE) - set(observed.materia_base)
    proxies = base.loc[base.anio.eq(2025) & base.materia_base.isin(missing)]
    templates = pd.concat([observed, proxies], ignore_index=True)
    if set(templates.materia_base) != set(CORE):
        raise ValueError("Falta una referencia anterior a 2026 para simular alguna materia.")
    rng = np.random.default_rng(202312)
    individuals, aggregate = [], []
    for year in YEARS:
        for run in range(1, REPLICATES + 1):
            offsets = defaultdict(int)
            for row in templates.itertuples():
                subject = row.materia_base
                total = round(row.cantidad_fuente * (1 + np.clip(rng.normal(0, 0.12), -0.25, 0.25)))
                section = requests_for_section(subject, total, row.id_registro, year, run, offsets[subject], rng)
                offsets[subject] += total
                individuals.extend(section)
                aggregate.append({"anio": year, "hoja": row.hoja, "periodo": row.periodo,
                                  "carrera": row.carrera, "clave_materia": subject, "asignatura": subject,
                                  "id_registro": f"SIM-{year}-R{run}-{row.id_registro}", "origen_objetivo": "SINTETICO",
                                  "objetivo_prototipo": sum(r["elegible"] for r in section), "replica": run,
                                  "id_plantilla": row.id_registro, "anio_plantilla": row.anio,
                                  "origen_plantilla": row.naturaleza_cantidad, "solicitudes_simuladas": total})
    return individuals, pd.DataFrame(aggregate)


def saved_data(folder):
    names = ("solicitudes_historicas_simuladas", "base_sintetica_por_paralelo", "base_entrenamiento_y_prueba",
             "solicitudes_2026_por_estudiante")
    paths = [folder / f"{name}.csv" for name in names]
    missing = [path.name for path in paths if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Faltan datos guardados en {folder}: " + ", ".join(missing))
    individuals, grouped, base, requests = (pd.read_csv(path, sep=";", encoding="utf-8-sig", keep_default_na=False) for path in paths)
    if set(grouped.asignatura) != set(CORE) or set(grouped.anio) != set(YEARS) or not grouped.id_registro.is_unique:
        raise ValueError("La base guardada de entrenamiento debe contener las seis materias de 2016 a 2022 con identificadores únicos.")
    if set(requests.materia) != set(CORE) or not requests.anio.eq(2026).all():
        raise ValueError("Las solicitudes guardadas deben corresponder a las seis materias de 2026.")
    requests = requests.assign(franja_asignada="", docente_asignado="")
    return len(individuals), grouped, base.loc[base.anio.eq(2026), MODEL_COLUMNS], requests.to_dict("records")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrada", type=Path, required=True)
    parser.add_argument("--excel-2024-corregido", type=Path, required=True)
    parser.add_argument("--salida", type=Path, required=True)
    parser.add_argument("--datos-guardados", type=Path, default=DESKTOP_DATA)
    parser.add_argument("--regenerar-datos", action="store_true", help="Crea otra simulación en una carpeta de salida distinta.")
    args = parser.parse_args(argv)
    if args.salida.resolve() == args.datos_guardados.resolve():
        raise ValueError("Selecciona una carpeta de salida distinta a la de los datos guardados.")
    print("[Progreso] Leyendo los Excel de Emprendimiento y la copia corregida de 2024.", flush=True)
    audit = prepare(args.entrada, corrected_2024=args.excel_2024_corregido, extraordinary_2025=True)
    aliases = {alias: subject for subject in CORE for alias in SUBJECTS[subject]}
    audit["materia_base"] = audit.asignatura.map(aliases)
    eligible_rows = audit.materia_base.notna() & audit.motivo.eq("Incluida") & audit.cantidad_fuente.ge(0)
    base = audit.loc[eligible_rows].copy()
    base = base.assign(clave_materia=base.materia_base, asignatura=base.materia_base, periodo="PAE1",
                       id_registro=base.anio.astype(str) + "-EMP-" + base.fila_excel.astype(str),
                       objetivo_prototipo=base.cantidad_fuente,
                       origen_objetivo=np.where(base.anio.eq(2023), "OBSERVADO", "PROYECCION_INSTITUCIONAL"))
    prior = base.loc[base.anio.lt(2026), MODEL_COLUMNS]
    current = base.loc[base.anio.eq(2026)]
    if set(current.materia_base) != set(CORE):
        raise ValueError("El archivo de 2026 debe contener las seis materias seleccionadas.")
    args.salida.mkdir(parents=True, exist_ok=True)
    if args.regenerar_datos:
        # Preserve the random draws for the established evaluation set.
        all_names = {alias for values in SUBJECTS.values() for alias in values}
        simulated = simulation_base(audit.loc[audit.asignatura.isin(all_names)].copy(), include_projections=True)
        simulated = simulated.loc[simulated.materia_base.notna()]
        individuals, grouped = historical_cohorts(simulated)
        test = simulated.loc[simulated.anio.eq(2026)].copy()
        test = test.assign(clave_materia=test.materia_base, asignatura=test.materia_base)[MODEL_COLUMNS]
        rng = np.random.default_rng(202612)
        forecast = test.groupby("asignatura").objetivo_prototipo.sum().reindex(CORE).astype(int).to_dict()
        requests = [row for subject, total in forecast.items() for row in requests_for_section(subject, total, "", 2026, 1, 0, rng)]
        individual_count = len(individuals)
        save(args.salida, "solicitudes_historicas_simuladas", individuals)
        save(args.salida, "base_sintetica_por_paralelo", grouped)
        data_source = "Los datos simulados se generaron explícitamente para esta corrida."
    else:
        print("[Progreso] Cargando los datos dummy guardados y la prueba de 2026.", flush=True)
        individual_count, grouped, test, requests = saved_data(args.datos_guardados)
        if not test.id_registro.is_unique or set(test.id_registro) != set(current.id_registro):
            raise ValueError("Las filas del Excel de 2026 no coinciden con la prueba guardada de las seis materias.")
        data_source = f"Datos simulados reutilizados desde {args.datos_guardados.resolve()}."
    forecast = (pd.DataFrame(requests).groupby("materia").size().reindex(CORE).astype(int).to_dict())
    save(args.salida, "reglas_curriculares", [
        {"carrera": career, "materia": subject, "primera_linea": subject in FIRST_LINE,
         "prerrequisito": PREREQUISITES.get(subject, ""), "estados_aceptados": " / ".join(PASSED) if subject in PREREQUISITES else "",
         "franja_obligatoria": SLOTS[0] if subject == STRATEGY else ""}
        for career in CAREERS for subject in CORE
    ])
    reference = pd.concat([prior, test], ignore_index=True)
    training = pd.concat([prior, grouped, test], ignore_index=True)
    save(args.salida, "base_entrenamiento_y_prueba", training)
    print(f"[Progreso] Entrenando XGBoost, CatBoost y los demás métodos con {len(prior)} registros de referencia.", flush=True)
    original_metrics, original_pred = evaluate_models(reference, round_predictions=False)
    print(f"[Progreso] Entrenando con {len(prior) + len(grouped)} registros y evaluando las predicciones.", flush=True)
    expanded_metrics, expanded_pred = evaluate_models(training, round_predictions=False)
    pd.testing.assert_frame_equal(original_pred[MODEL_COLUMNS[-3:]].reset_index(drop=True), expanded_pred[MODEL_COLUMNS[-3:]].reset_index(drop=True))
    save(args.salida, "comparacion_modelos", original_metrics.merge(expanded_metrics, on=["modelo", "n_prueba", "periodo_prueba", "naturaleza_prueba"],
                                                                     suffixes=("_sin_dummy", "_con_dummy"), validate="one_to_one"))
    save(args.salida, "predicciones_2026", original_pred.merge(
        expanded_pred.drop(columns=["anio", "carrera", "asignatura", "objetivo_prototipo", "origen_objetivo"]),
        on="id_registro", suffixes=("_sin_dummy", "_con_dummy"), validate="one_to_one",
    ))

    candidates = {subject: set(rows.docente_id) - {""} for subject, rows in current.groupby("materia_base")}
    availability = {teacher: sorted(range(len(SLOTS)), key=lambda slot: stable_effect(f"{SEED}|{teacher}|{slot}", 1))[:CANDIDATE_SLOTS]
                    for teacher in sorted(set().union(*candidates.values()))}
    print(f"[Progreso] CP-SAT está asignando docentes y franjas para {len(forecast)} materias.", flush=True)
    status, schedule, details, assigned = plan(forecast, candidates, availability, individual_requests=requests)
    print("[Progreso] Guardando el horario y el resumen de cobertura.", flush=True)
    save(args.salida, "horario_resultante", schedule,
         ["materia", "docente", "numero_franja", "franja", "cupos", "solicitudes_asignadas", "paralelo"])
    save(args.salida, "demanda_y_cobertura_por_materia", details)
    save(args.salida, "solicitudes_2026_por_estudiante", assigned)
    totals = {key: sum(row[key] for row in details) for key in ("solicitudes_simuladas", "elegibles", "bloqueadas_por_prerrequisito", "asignadas", "elegibles_sin_cupo")}
    save(args.salida, "resumen_2026", [{"estado_solver": status, "paralelos": len(schedule), **totals}])
    (args.salida / "alcance_del_ensayo.txt").write_text(
        "Ensayo de seis materias para las cinco carreras de Emprendimiento, Negocios y Economía.\n"
        f"{data_source}\n"
        "Cada réplica simula una población alternativa del mismo año y se identifica por separado. "
        "Se usaron cinco réplicas por año de 2016 a 2022, con variaciones acotadas de ±25 % sobre las cantidades de referencia. "
        "Matemática I y II se simularon a partir de proyecciones de 2025 por falta de matrícula observada de 2023. "
        "El resto se simuló a partir de la matrícula observada de 2023. Las réplicas derivan de esas referencias y no son historiales observados.\n"
        "Se simularon prerrequisitos aprobados, homologados y pendientes. Solo las solicitudes elegibles se agregaron como objetivo de los datos dummy. "
        "Los conteos institucionales de 2023, 2024 y 2025 se conservaron como referencia original. La prueba de 2026 se reservó para evaluar ambos entrenamientos.\n"
        "CP-SAT recibe solicitudes simuladas de 2026 separadas del entrenamiento. Matemática I y Gestión Contable pueden corresponder al mismo estudiante "
        "y se evita su cruce. Administración Estratégica solo puede abrirse el lunes y miércoles de 07:00 a 09:00. "
        "La capacidad y disponibilidad docente corresponden a los supuestos del ensayo.\n",
        encoding="utf-8-sig",
    )
    print(data_source)
    print(f"{individual_count} solicitudes históricas, {len(grouped)} registros de entrenamiento simulados.")
    print(f"Entrenamiento: {len(prior)} frente a {len(prior) + len(grouped)} registros. Prueba común: {len(test)} registros simulados de 2026.")
    print(pd.Series({"estado": status, "paralelos": len(schedule), **totals}).to_string())


if __name__ == "__main__":
    main()
