"""Regenera los datos sintéticos de EMP y ejecuta pruebas cronológicas y CP-SAT."""

import argparse
from pathlib import Path
from shutil import make_archive

import ampliar_pruebas_tesis as pruebas
from analizar_facultad_emprendimiento import EMPTY, prepare
from prepare_synthetic_development import SEED, add_simulation, evaluate_models, pd


ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "outputs" / "emprendimiento_base_regenerada"


def simulation_base(audit, *, include_projections=False):
    confirmed = audit.motivo.eq("Incluida")
    conditional = (
        audit.anio.eq(2024)
        & audit.facultad.eq("EMPRENDIMIENTO")
        & audit.tipo_periodo.eq("Extraordinario")
        & (audit.motivo.eq("Cantidad sin encabezado concordante") | confirmed)
    )
    selected = audit[(confirmed | conditional) & audit.cantidad_fuente.ge(0)].copy()
    selected["solo_sensibilidad"] = conditional.loc[selected.index]
    selected["id_registro"] = selected.anio.astype(str) + "-EMP-" + selected.fila_excel.astype(str)
    selected["periodo"] = "PAE1"
    selected["clave_materia"] = (selected.codigo + " | " + selected.asignatura).where(
        ~selected.codigo.isin(EMPTY), "NOMBRE: " + selected.asignatura)
    selected["calidad_clave"] = selected.clave_completa.map({True: "ALTA", False: "BAJA"})
    # The reused generator only needs a teacher field to derive IDs. These inputs are already pseudonyms.
    selected["docente"] = selected.docente_id
    # Keep the same 2024 draws before the 2026 draws so the holdout stays comparable.
    simulation_input = selected.loc[~selected.anio.eq(2025)] if include_projections else selected
    simulated = add_simulation(simulation_input).drop(columns="docente")
    simulated["docente_id"] = simulation_input.docente_id
    simulated["columna_cantidad_excel"] = simulated.anio.map({2023: "V", 2024: "K", 2026: "R"})
    assert simulated.id_registro.is_unique
    assert set(simulated.hoja) == {"EMP"} and set(simulated.tipo_periodo) == {"Extraordinario"}
    observed = simulated.anio.eq(2023)
    assert simulated.loc[observed, "matricula_observada"].equals(simulated.loc[observed, "cantidad_fuente"])
    assert simulated.loc[observed, "matricula_sintetica_central"].isna().all()
    assert simulated.loc[~observed, "matricula_observada"].isna().all()
    assert simulated.matricula_sintetica_central.notna().equals(~observed)
    if include_projections:
        projection_rows = selected.motivo.eq("Incluida") & selected.anio.isin([2024, 2025])
        projections = selected.loc[projection_rows].drop(columns="docente").assign(
            solo_sensibilidad=False, columna_cantidad_excel="R", origen_objetivo="PROYECCION_INSTITUCIONAL",
        )
        projections["objetivo_prototipo"] = projections.cantidad_fuente
        simulated = pd.concat([simulated.loc[~simulated.anio.eq(2024)], projections], ignore_index=True)
    return simulated


def evaluate(base):
    primary = base[~base.solo_sensibilidad]
    metrics, detail = [], []
    cases = (
        ("Principal sin 2024", primary, False),
        ("Sensibilidad a claves incompletas", primary, True),
        ("Sensibilidad con columna K de 2024", base, False),
    )
    for case, training_pool, complete_only in cases:
        result, pred = evaluate_models(training_pool, only_complete_train=complete_only, round_predictions=False)
        source_test = base[base.anio.eq(2026)].set_index("id_registro")
        assert list(pred.id_registro) == list(source_test.index)
        pred = pred.join(source_test[["fila_excel", "clave_materia", "cantidad_fuente", "calidad_clave"]],
                         on="id_registro").rename(columns={"cantidad_fuente": "Proyección institucional"})
        match = pred.calidad_clave.eq("ALTA")
        for label, evaluation in (("Todas las filas de 2026", pred), ("Claves completas de 2026", pred[match])):
            for name in [*pruebas.MODELS, "Proyección institucional"]:
                metrics.append({"prueba": case, "subconjunto": label, "modelo": name,
                                "n_entrenamiento": int(result.n_entrenamiento.iloc[0]) if name in pruebas.MODELS else None,
                                "n_prueba": len(evaluation), "objetivo": "Sintético 2026",
                                **pruebas.errors(evaluation.objetivo_prototipo, evaluation[name])})
        detail.append(pred.assign(prueba=case))
    table = pd.DataFrame(metrics)
    predictions = pd.concat(detail, ignore_index=True)
    pruebas.save("metricas_tecnicas_EMP", table)
    pruebas.save("predicciones_sobre_objetivo_sintetico", predictions)
    print(table[table.subconjunto.eq("Todas las filas de 2026")].to_string(index=False))
    return predictions[predictions.prueba.eq(cases[0][0])]


def last_observed(base, pred):
    keys = ["carrera", "codigo", "asignatura"]
    matchable = base[base.anio.isin([2023, 2026]) & ~base[keys].isin(EMPTY).any(axis=1)].copy()
    complete = matchable.groupby(["anio", *keys]).clave_completa.transform("all")
    matchable = matchable[complete]
    previous = matchable[matchable.anio.eq(2023)].groupby(keys).agg(
        matricula_observada_2023=("matricula_observada", "sum"), filas_2023=("id_registro", "size"))
    names = ["Proyección institucional", *pruebas.MODELS]
    test = matchable[matchable.anio.eq(2026)].join(pred.set_index("id_registro")[names], on="id_registro")
    group = test.groupby(keys).agg(
        objetivo_sintetico_2026=("objetivo_prototipo", "sum"), filas_2026=("id_registro", "size"),
        **{name: (name, "sum") for name in names})
    paired = group.join(previous, how="inner").reset_index()
    paired["error_absoluto_ultima_matricula"] = (
        paired.objetivo_sintetico_2026 - paired.matricula_observada_2023).abs()
    pruebas.save("referencia_ultima_matricula_EMP", paired)
    print(f"Grupos 2026 elegibles: {len(group)}. Grupos emparejados: {len(paired)}.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrada", type=Path, default=Path.home() / "Downloads")
    parser.add_argument("--salida", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    pruebas.OUT = args.salida
    pruebas.OUT.mkdir(parents=True, exist_ok=True)
    print("[Progreso] Leyendo los cuatro Excel de Emprendimiento.", flush=True)
    audit = prepare(args.entrada)
    base = simulation_base(audit)
    audit["uso_en_experimento"] = audit.set_index(["anio", "fila_excel"]).index.map(
        base.set_index(["anio", "fila_excel"]).solo_sensibilidad.map(
            {True: "Sensibilidad 2024", False: "Principal"})).fillna("Excluida")
    pruebas.save("auditoria_fuentes_EMP", audit.drop(columns="docente_id"))
    coverage = audit.groupby(["anio", "tipo_periodo", "naturaleza_cantidad", "motivo",
                              "uso_en_experimento"]).size().rename("filas").reset_index()
    pruebas.save("cobertura_EMP", coverage)
    pruebas.save("base_sintetica_EMP", base.drop(columns="docente_id"))
    print(coverage.to_string(index=False))
    print("[Progreso] Evaluando los modelos de predicción.", flush=True)
    pred = evaluate(base)
    last_observed(base, pred)
    solver_base = base[base.anio.eq(2026) & base.clave_completa & base.docente_id.ne("")].copy()
    assert len(solver_base) > 0
    print(f"Semilla: {SEED}. Filas elegibles para CP-SAT: {len(solver_base)}.")
    print("[Progreso] CP-SAT está comprobando los escenarios de demanda y disponibilidad.", flush=True)
    pruebas.stress_test(solver_base)
    stress = pd.read_csv(pruebas.OUT / "escenarios_CP_SAT.csv", sep=";")
    central = stress[stress.franjas_por_docente.eq(7) & stress.variacion_demanda_pct.isin([-10, 0, 10])].copy()
    central.insert(1, "nivel", central.variacion_demanda_pct.map({-10: "Bajo", 0: "Central", 10: "Alto"}))
    central["uso_capacidad_nominal_pct"] = (
        100 * central.demanda_sintetica / (central.paralelos_requeridos * pruebas.CAPACITY))
    pruebas.save("escenarios_bajo_central_alto", central)
    print(central[["nivel", "demanda_sintetica", "paralelos_requeridos", "estado"]].to_string(index=False))
    make_archive(str(pruebas.OUT), "zip", root_dir=pruebas.OUT)
    print(pruebas.OUT.resolve())


if __name__ == "__main__":
    main()
