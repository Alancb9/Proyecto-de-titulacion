"""Auditoría y prueba técnica para EMP con los archivos entregados por separado."""
from hashlib import sha256
from pathlib import Path

import ampliar_pruebas_tesis as pruebas
from prepare_synthetic_development import (
    find_header, header_map, load_workbook, norm, number, pd,
)


FILES = {
    2023: "2023 (1) (1)",
    2024: "2024 (1)",
    2025: "2025 (1)",
    2026: "2026 (2) (1)",
}
EMPTY = {"", "N/A", "N.A.", "NA", "-"}


def read_year(path, year, *, corrected_2024=False, extraordinary_2025=False):
    book = load_workbook(path, data_only=True)
    sheet = book["EMP"]
    head = find_header(sheet)
    columns = header_map(sheet, head)
    if year == 2024 and not corrected_2024:
        columns.update(asignatura=10, estudiantes=11, codigo=None, paralelo=None)
    rows = []
    for i in range(head + 1, sheet.max_row + 1):
        raw = {key: sheet.cell(i, col).value if col else None for key, col in columns.items()}
        subject, code = norm(raw["asignatura"]), norm(raw["codigo"])
        if subject in EMPTY and code in EMPTY:
            continue
        period = norm(raw["periodo"])
        pid = sheet.cell(i, 3).value if year != 2023 else None
        faculty = norm(raw["facultad"])
        amount = number(raw["estudiantes"])
        kind = "Extraordinario" if (year == 2023 and period == "PAE1") or pid == 0 else (
            "Regular" if pid == 1 else "Sin confirmar")
        provenance = ("Matrícula registrada" if year == 2023 else
                      "Cantidad sin encabezado concordante" if year == 2024 and not corrected_2024 else "Proyección institucional")
        teacher = norm(raw["docente"])
        rows.append({
            "anio": year, "hoja": "EMP", "fila_excel": i, "periodo": period,
            "id_periodo": pid, "tipo_periodo_en_excel": kind,
            "tipo_periodo": "Extraordinario" if year == 2025 and extraordinary_2025 else kind,
            "archivo_fuente": path.name, "facultad": faculty,
            "carrera": norm(raw["carrera"]), "codigo": code, "asignatura": subject,
            "paralelo": norm(raw["paralelo"]), "cantidad_fuente": amount,
            "naturaleza_cantidad": provenance,
            "docente_id": "DOC-" + sha256(teacher.encode()).hexdigest()[:8] if teacher not in EMPTY else "",
        })
    book.close()
    return rows


def input_workbooks(folder, *, corrected_2024=None):
    files = {year: folder / f"Planificación Académica_Extraord_{suffix}.xlsx" for year, suffix in FILES.items()}
    if corrected_2024 is not None:
        files[2024] = corrected_2024
    missing = [path.name for path in files.values() if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Selecciona la carpeta que contiene directamente los cuatro Excel de Emprendimiento.\n"
                                f"Carpeta seleccionada: {folder}\nFaltan: " + ", ".join(missing))
    return files


def prepare(downloads, *, corrected_2024=None, extraordinary_2025=False):
    files = input_workbooks(downloads, corrected_2024=corrected_2024)
    rows = [record for year, path in files.items() for record in read_year(
        path, year, corrected_2024=corrected_2024 is not None, extraordinary_2025=extraordinary_2025)]
    df = pd.DataFrame(rows)
    df["clave_completa"] = ~df[["codigo", "paralelo"]].isin(EMPTY).any(axis=1)
    df["motivo"] = "Incluida"
    df.loc[df.cantidad_fuente.isna(), "motivo"] = "Sin cantidad numérica"
    df.loc[df.naturaleza_cantidad.eq("Cantidad sin encabezado concordante"), "motivo"] = "Cantidad sin encabezado concordante"
    df.loc[df.tipo_periodo.ne("Extraordinario"), "motivo"] = "Periodo regular o sin confirmar"
    df.loc[df.anio.ne(2023) & df.facultad.ne("EMPRENDIMIENTO") & df.motivo.eq("Incluida"),
           "motivo"] = "Facultad de apertura distinta o sin confirmar"
    keys = ["anio", "periodo", "carrera", "codigo", "paralelo"]
    complete = df[df.motivo.eq("Incluida") & df.clave_completa]
    conflicts = complete.groupby(keys, dropna=False).cantidad_fuente.transform("nunique").gt(1)
    df.loc[complete.index[conflicts], "motivo"] = "Conteos distintos para una misma clave"
    duplicates = complete.loc[~conflicts].duplicated(keys)
    df.loc[duplicates.index[duplicates], "motivo"] = "Clave repetida con igual conteo"
    return df


def compare_years(base):
    # Exclude incomplete groups rather than summing only some of their sections.
    keys = ["carrera", "codigo", "asignatura"]
    subset = base[base.motivo.eq("Incluida") & ~base[keys].isin(EMPTY).any(axis=1)].copy()
    valid = subset.groupby(["anio", *keys]).clave_completa.transform("all")
    grouped = subset[valid].groupby(["anio", *keys]).agg(
        estudiantes=("cantidad_fuente", "sum"), paralelos=("fila_excel", "size"))
    if 2023 not in grouped.index.get_level_values("anio") or 2026 not in grouped.index.get_level_values("anio"):
        return pd.DataFrame()
    return grouped.xs(2023).add_suffix("_observado_2023").join(
        grouped.xs(2026).add_suffix("_proyectado_2026"), how="inner").reset_index()


def main():
    pruebas.OUT = Path(__file__).resolve().parent / "outputs/facultad_emprendimiento"
    pruebas.OUT.mkdir(parents=True, exist_ok=True)
    audit = prepare(Path.home() / "Downloads")
    pruebas.save("auditoria_filas_EMP", audit.drop(columns="docente_id"))
    summary = audit.groupby(["anio", "tipo_periodo", "naturaleza_cantidad", "motivo"]).size().rename("filas").reset_index()
    pruebas.save("cobertura_EMP", summary)
    print(summary.to_string(index=False))
    pair = compare_years(audit)
    if not pair.empty:
        pruebas.save("coincidencias_matricula_2023_proyeccion_2026", pair)
    print("Grupos observados 2023 y proyectados 2026 comparables:", len(pair))
    usable = audit[audit.motivo.eq("Incluida") & audit.anio.eq(2026) & audit.clave_completa & audit.docente_id.ne("")].copy()
    # The common solver expects a scenario center. Here it is the institution's projection.
    usable["matricula_sintetica_central"] = usable["cantidad_fuente"]
    usable["clave_materia"] = usable["codigo"] + " | " + usable["asignatura"]
    assert len(usable) > 0 and usable.cantidad_fuente.ge(0).all()
    print("Filas de 2026 con proyección, clave y docente para CP-SAT:", len(usable))
    pruebas.stress_test(usable, demand_column_label="proyeccion_2026_ajustada_por_escenario")
    scenarios = pd.read_csv(pruebas.OUT / "escenarios_CP_SAT.csv", sep=";")
    print(scenarios[scenarios.variacion_demanda_pct.eq(0)].to_string(index=False))
    print("Resultados:", pruebas.OUT)


if __name__ == "__main__":
    main()
