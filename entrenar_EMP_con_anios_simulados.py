"""Compara el entrenamiento de EMP antes y después de añadir cohortes sintéticas."""

import argparse
from pathlib import Path

from prepare_synthetic_development import evaluate_models, np, pd


ROOT = Path(__file__).resolve().parent
BASE = ROOT / "outputs" / "emprendimiento_base_regenerada" / "base_sintetica_EMP.csv"
OUTPUT = ROOT / "outputs" / "entrenamiento_EMP_2021_2022"
YEARS = (2021, 2022)
ADDITIONAL_YEARS = (2019, 2020)
EXTENDED_OUTPUT = ROOT / "outputs" / "entrenamiento_EMP_2019_2022"
EARLIER_YEARS = (2016, 2017, 2018)
EARLIER_OUTPUT = ROOT / "outputs" / "entrenamiento_EMP_2016_2022"
PROJECTION_OUTPUT = ROOT / "outputs" / "entrenamiento_EMP_con_proyecciones_2024_2025"
PROJECTION_YEARS = (2024, 2025)
SEED = 202312
NOISE_STD = 0.08
NOISE_LIMIT = 0.20


def make_cohorts(observed, years=YEARS):
    rng = np.random.default_rng(SEED)
    # El orden de generación conserva los sorteos de los ensayos anteriores.
    observed = observed.assign(id_plantilla=observed.id_registro).sort_values("id_registro")
    cohorts = []
    for year in years:
        variation = rng.normal(0, NOISE_STD, len(observed)).clip(-NOISE_LIMIT, NOISE_LIMIT)
        factor = (1 + variation).round(8)
        enrollment = np.maximum(0, np.rint(observed.matricula_observada * factor)).astype(int)
        cohorts.append(observed.assign(
            anio=year,
            anio_plantilla=2023,
            id_registro=str(year) + "-SIM-" + observed.id_plantilla,
            fila_excel=pd.NA,
            cantidad_fuente=np.nan,
            factor_sintetico=factor,
            matricula_observada=np.nan,
            matricula_sintetica_central=enrollment,
            objetivo_prototipo=enrollment,
            origen_objetivo="SINTETICO",
            procedencia="Simulación a partir de 2023",
        ))
    return pd.concat(cohorts, ignore_index=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrada", type=Path, default=BASE)
    parser.add_argument("--salida", type=Path)
    experiments = parser.add_mutually_exclusive_group()
    experiments.add_argument("--agregar-2019-2020", action="store_true",
                             help="Compara el entrenamiento con 2021–2022 frente a la ampliación con 2019–2020.")
    experiments.add_argument("--agregar-2016-2018", action="store_true",
                             help="Compara el entrenamiento con 2019–2022 frente a la ampliación con 2016–2018.")
    experiments.add_argument("--agregar-proyecciones-2024-2025", action="store_true",
                             help="Compara el entrenamiento con 2016–2023 frente a la ampliación con proyecciones de 2024 y 2025.")
    args = parser.parse_args(argv)

    source = pd.read_csv(args.entrada, sep=";", encoding="utf-8-sig", keep_default_na=False)
    for column in ("cantidad_fuente", "matricula_observada", "matricula_sintetica_central", "factor_sintetico"):
        source[column] = pd.to_numeric(source[column].replace("", np.nan))
    observed = source.loc[source.anio.eq(2023) & source.origen_objetivo.eq("OBSERVADO")].assign(
        procedencia="Matrícula registrada", uso="Entrenamiento en ambas corridas",
    )
    test = source.loc[source.anio.eq(2026) & source.origen_objetivo.eq("SINTETICO")].assign(
        procedencia="Simulación a partir de la proyección de 2026", uso="Prueba en ambas corridas",
    )
    if observed.empty or test.empty or set(observed.hoja).union(test.hoja) != {"EMP"}:
        raise ValueError("La base debe contener los registros de EMP observados en 2023 y simulados en 2026.")
    np.testing.assert_array_equal(observed.objetivo_prototipo, observed.matricula_observada)
    np.testing.assert_array_equal(test.objetivo_prototipo, test.matricula_sintetica_central)

    training_stages = [pd.concat([observed, test], ignore_index=True)]
    cohorts = [YEARS]
    default_output = OUTPUT
    if args.agregar_2019_2020 or args.agregar_2016_2018 or args.agregar_proyecciones_2024_2025:
        cohorts.append(ADDITIONAL_YEARS)
        default_output = EXTENDED_OUTPUT
    if args.agregar_2016_2018 or args.agregar_proyecciones_2024_2025:
        cohorts.append(EARLIER_YEARS)
        default_output = EARLIER_OUTPUT
    if args.agregar_proyecciones_2024_2025:
        default_output = PROJECTION_OUTPUT
    output = args.salida or default_output
    historical = make_cohorts(observed, [year for batch in cohorts for year in batch])
    for index, batch in enumerate(cohorts):
        last_cohort = index == len(cohorts) - 1 and not args.agregar_proyecciones_2024_2025
        use = "Entrenamiento ampliado" if last_cohort else "Entrenamiento en ambas corridas"
        added = historical[historical.anio.isin(batch)].assign(uso=use)
        # Preserve the earlier fits' input order as well as their records.
        stage = [training_stages[-1], added] if index else [added, training_stages[-1]]
        training_stages.append(pd.concat(stage, ignore_index=True))
    if args.agregar_proyecciones_2024_2025:
        projections = source.loc[
            source.anio.isin(PROJECTION_YEARS) & source.origen_objetivo.eq("PROYECCION_INSTITUCIONAL")
        ].assign(procedencia="Proyección institucional", uso="Entrenamiento ampliado")
        if set(projections.anio) != set(PROJECTION_YEARS) or not projections.cantidad_fuente.ge(0).all():
            raise ValueError("Se requieren proyecciones institucionales válidas de 2024 y 2025.")
        np.testing.assert_array_equal(projections.objetivo_prototipo, projections.cantidad_fuente)
        training_stages.append(pd.concat([training_stages[-1], projections], ignore_index=True))
    comparison_base, extended_base = training_stages[-2:]
    if not extended_base.id_registro.is_unique:
        raise ValueError("Los identificadores de la base ampliada deben ser únicos.")
    original_metrics, original_predictions = evaluate_models(comparison_base, round_predictions=False)
    extended_metrics, extended_predictions = evaluate_models(extended_base, round_predictions=False)
    identity = ["id_registro", "anio", "carrera", "asignatura", "objetivo_prototipo", "origen_objetivo"]
    pd.testing.assert_frame_equal(original_predictions[identity].reset_index(drop=True),
                                  extended_predictions[identity].reset_index(drop=True))

    metrics = original_metrics.merge(
        extended_metrics, on=["modelo", "n_prueba", "periodo_prueba", "naturaleza_prueba"],
        suffixes=("_original", "_ampliado"), validate="one_to_one",
    )
    for metric in ("mae", "rmse"):
        metrics["cambio_" + metric] = metrics[metric + "_ampliado"] - metrics[metric + "_original"]
    prediction_columns = list(metrics.modelo)
    predictions = original_predictions.merge(
        extended_predictions[["id_registro", *prediction_columns]], on="id_registro",
        suffixes=(" | Original", " | Ampliado"), validate="one_to_one",
    )
    workbook_data = extended_base.sort_values("anio", kind="stable").assign(
        proyeccion_institucional=extended_base.cantidad_fuente.where(extended_base.anio.ge(2024)),
    )[[
        "anio", "hoja", "carrera", "codigo", "asignatura", "paralelo", "procedencia", "uso",
        "objetivo_prototipo", "matricula_observada", "proyeccion_institucional",
        "matricula_sintetica_central", "id_registro", "fila_excel", "anio_plantilla",
        "id_plantilla", "factor_sintetico", "periodo", "clave_materia", "calidad_clave", "origen_objetivo",
    ]]

    export_data = output / ".verificacion"
    export_data.mkdir(parents=True, exist_ok=True)
    for filename, frame in (
        ("base_EMP_entrenamiento_ampliado", workbook_data),
        ("comparacion_modelos_EMP", metrics),
        ("predicciones_EMP_2026", predictions),
    ):
        frame.to_csv(output / f"{filename}.csv", sep=";", encoding="utf-8-sig", index=False)
        frame.to_json(export_data / f"{filename}.json", orient="split", index=False, force_ascii=False,
                      double_precision=15)
    print(workbook_data.groupby(["anio", "procedencia"]).size().to_string())
    print(metrics[["modelo", "mae_original", "mae_ampliado", "cambio_mae", "rmse_original",
                   "rmse_ampliado"]].to_string(index=False))


if __name__ == "__main__":
    main()
