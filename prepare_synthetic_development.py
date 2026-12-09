from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import unicodedata
from collections import defaultdict
from pathlib import Path

PROJECT = Path(__file__).resolve().parent

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor
from openpyxl import load_workbook
from ortools.sat.python import cp_model
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBRegressor


SOURCE_DIR = Path(os.environ.get("TESIS_EXCEL_ORIGINALES", PROJECT / "datos" / "ensayo_original"))
FILES = {year: SOURCE_DIR / f"Planificación Académica_Extraord_{year}{' _2_' if year == 2026 else ''}.xlsx"
         for year in range(2023, 2027)}

OUT = PROJECT / "outputs" / "desarrollo_sintetico_20261205"
SEED = 20261205
FOCUS_SHEETS = {"EMP", "FEI"}


def clean(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("\n", " ").split()).strip()


def norm(value) -> str:
    text = clean(value)
    text = "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text.upper()).strip()


def number(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return None
        return float(value)
    try:
        return float(clean(value).replace(",", "."))
    except ValueError:
        return None


def stable_effect(text: str, amplitude: float) -> float:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    u = int.from_bytes(digest[:8], "big") / (2**64 - 1)
    return (u * 2 - 1) * amplitude


def find_header(ws):
    for r in range(1, min(ws.max_row or 1, 80) + 1):
        vals = [norm(ws.cell(r, c).value) for c in range(1, (ws.max_column or 1) + 1)]
        if any("ASIGNATURA" in v for v in vals) and any(v.startswith("COD MATERIA") or v == "COD" for v in vals):
            return r
    return None


def header_map(ws, r):
    headers = {c: norm(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)}

    def first(test):
        return next((c for c, h in headers.items() if test(h)), None)

    return {
        "periodo": first(lambda h: "NOMBRE DEL PERIODO" in h or h == "PERIODO ACADEMICO"),
        "facultad": first(lambda h: "FACULTAD QUE APERTURA" in h),
        "carrera": first(lambda h: "CARRERA (DE LA MATERIA)" in h),
        "docente": first(lambda h: "APELLIDOS Y NOMBRES" in h),
        "codigo": first(lambda h: h.startswith("COD MATERIA") or h == "COD"),
        "paralelo": first(lambda h: h == "PAR" or h.startswith("PAR.")),
        "asignatura": first(lambda h: "ASIGNATURA" in h),
        "horas": first(lambda h: h == "HORAS"),
        "creditos": first(lambda h: h in {"CR", "CRED.", "CRED", "CREDITOS"}),
        "estudiantes": first(lambda h: "ESTUDIANTES PROYECTADOS" in h or "EST. MATRICULADO" in h),
        "dias": first(lambda h: h == "DIAS"),
        "horario": first(lambda h: h == "HORARIO"),
        "aula": first(lambda h: "AULA" in h),
    }


def extract_focus():
    rows = []
    missing = [str(path) for path in FILES.values() if not path.is_file()]
    if missing:
        raise FileNotFoundError("Faltan los Excel del ensayo original:\n" + "\n".join(missing))
    for year, path in FILES.items():
        wb = load_workbook(path, data_only=True, read_only=False)
        for sheet_name in sorted(FOCUS_SHEETS):
            if sheet_name not in wb.sheetnames:
                continue
            ws = wb[sheet_name]
            hr = find_header(ws)
            if not hr:
                continue
            cmap = header_map(ws, hr)
            for r in range(hr + 1, ws.max_row + 1):
                # EMP 2024 uses a compact B:M layout that does not match its own header.
                if year == 2024 and sheet_name == "EMP":
                    raw = {
                        "periodo": ws.cell(r, 2).value,
                        "facultad": ws.cell(r, 4).value,
                        "carrera": ws.cell(r, 6).value,
                        "docente": ws.cell(r, 8).value,
                        "codigo": None,
                        "paralelo": None,
                        "asignatura": ws.cell(r, 10).value,
                        "horas": None,
                        "creditos": None,
                        "estudiantes": ws.cell(r, 11).value,
                        "dias": ws.cell(r, 12).value,
                        "horario": ws.cell(r, 13).value,
                        "aula": None,
                    }
                else:
                    raw = {k: (ws.cell(r, c).value if c else None) for k, c in cmap.items()}
                subject = clean(raw["asignatura"])
                code = clean(raw["codigo"])
                students = number(raw["estudiantes"])
                if not subject and not code:
                    continue
                if students is None:
                    continue
                course_key = norm(code) if code else f"NOMBRE:{norm(subject)}"
                parallel = clean(raw["paralelo"])
                reliable_key = bool(code and parallel)
                offering_key = "|".join(
                    [str(year), sheet_name, norm(raw["periodo"]), norm(raw["carrera"]), course_key, norm(parallel)]
                )
                if not reliable_key:
                    offering_key += f"|FILA:{r}"
                rows.append(
                    {
                        "anio": year,
                        "hoja": sheet_name,
                        "fila_origen": r,
                        "periodo": clean(raw["periodo"]),
                        "facultad": clean(raw["facultad"]),
                        "carrera": clean(raw["carrera"]),
                        "codigo_materia": code,
                        "clave_materia": course_key,
                        "paralelo": parallel,
                        "asignatura": subject,
                        "docente": clean(raw["docente"]),
                        "horas": number(raw["horas"]),
                        "creditos": number(raw["creditos"]),
                        "dias": clean(raw["dias"]),
                        "horario": clean(raw["horario"]),
                        "aula": clean(raw["aula"]),
                        "cantidad_fuente": students,
                        "tipo_cantidad_fuente": "MATRICULA_OBSERVADA" if year == 2023 else "PROYECCION_INSTITUCIONAL",
                        "clave_oferta": offering_key,
                        "calidad_clave": "ALTA" if reliable_key else "BAJA",
                    }
                )
        wb.close()
    df = pd.DataFrame(rows)
    # Exact keys can repeat because a row was duplicated or split by teacher activity. Keep one count.
    high = df[df["calidad_clave"] == "ALTA"].sort_values("fila_origen").drop_duplicates("clave_oferta", keep="first")
    low = df[df["calidad_clave"] == "BAJA"]
    out = pd.concat([high, low], ignore_index=True).sort_values(["anio", "hoja", "fila_origen"]).reset_index(drop=True)
    out.insert(0, "id_registro", [f"REG-{i:04d}" for i in range(1, len(out) + 1)])
    return out


def add_simulation(df):
    rng = np.random.default_rng(SEED)
    year_effect = {2024: -0.03, 2025: 0.02, 2026: 0.04}
    factors = []
    central = []
    for row in df.itertuples():
        if row.anio == 2023:
            factors.append(np.nan)
            central.append(np.nan)
            continue
        effect = (
            year_effect[row.anio]
            + stable_effect(norm(row.carrera), 0.05)
            + stable_effect(row.clave_materia, 0.07)
            + float(rng.normal(0, 0.07))
        )
        effect = float(np.clip(effect, -0.20, 0.20))
        factors.append(round(effect, 6))
        central.append(float(max(0, round(row.cantidad_fuente * (1 + effect)))))
    df = df.copy()
    df["docente_id"] = df["docente"].map(
        lambda value: ("DOC-" + hashlib.sha256(norm(value).encode("utf-8")).hexdigest()[:8].upper()) if norm(value) else ""
    )
    df["factor_sintetico"] = factors
    df["matricula_observada"] = np.where(df["anio"] == 2023, df["cantidad_fuente"], np.nan)
    df["matricula_sintetica_central"] = central
    df["matricula_sintetica_baja"] = np.where(df["anio"] == 2023, np.nan, np.maximum(0, np.rint(df["matricula_sintetica_central"] * 0.90)))
    df["matricula_sintetica_alta"] = np.where(df["anio"] == 2023, np.nan, np.rint(df["matricula_sintetica_central"] * 1.10))
    df["objetivo_prototipo"] = np.where(df["anio"] == 2023, df["matricula_observada"], df["matricula_sintetica_central"])
    df["origen_objetivo"] = np.where(df["anio"] == 2023, "OBSERVADO", "SINTETICO")
    return df


def evaluate_models(df, *, only_complete_train=False, round_predictions=True):
    model_df = df.dropna(subset=["objetivo_prototipo"]).copy()
    feature_cols = ["anio", "hoja", "periodo", "carrera", "clave_materia", "asignatura"]
    cat_cols = ["hoja", "periodo", "carrera", "clave_materia", "asignatura"]
    train = model_df[model_df["anio"] <= 2025].copy()
    if only_complete_train:
        train = train[train["calidad_clave"] == "ALTA"].copy()
    test = model_df[model_df["anio"] == 2026].copy()
    x_train = train[feature_cols]
    y_train = train["objetivo_prototipo"].astype(float)
    x_test = test[feature_cols]
    y_test = test["objetivo_prototipo"].astype(float)

    results = []
    predictions = test[["id_registro", "anio", "carrera", "asignatura", "objetivo_prototipo", "origen_objetivo"]].copy()

    def record(name, pred):
        pred = np.maximum(0, np.asarray(pred, dtype=float))
        results.append(
            {
                "modelo": name,
                "mae": float(mean_absolute_error(y_test, pred)),
                "rmse": float(math.sqrt(mean_squared_error(y_test, pred))),
                "n_entrenamiento": len(train),
                "n_prueba": len(test),
                "periodo_prueba": 2026,
                "naturaleza_prueba": "SINTETICA",
            }
        )
        predictions[name] = np.rint(pred) if round_predictions else pred

    record("Promedio global", np.repeat(y_train.mean(), len(test)))
    subject_means = train.groupby("clave_materia")["objetivo_prototipo"].mean()
    record("Promedio histórico por materia", test["clave_materia"].map(subject_means).fillna(y_train.mean()).to_numpy())

    pre = ColumnTransformer(
        [("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), cat_cols)],
        remainder="passthrough",
    )
    for name, estimator in [
        ("Regresión Ridge", Ridge(alpha=5.0)),
        ("Gradient Boosting", GradientBoostingRegressor(random_state=SEED, n_estimators=150, max_depth=3, learning_rate=0.05)),
        ("XGBoost", XGBRegressor(random_state=SEED, n_estimators=180, max_depth=4, learning_rate=0.05, objective="reg:squarederror", n_jobs=2)),
    ]:
        pipe = Pipeline([("prep", pre), ("model", estimator)])
        pipe.fit(x_train, y_train)
        record(name, pipe.predict(x_test))

    cat_train = train[feature_cols].copy()
    cat_test = test[feature_cols].copy()
    for c in cat_cols:
        cat_train[c] = cat_train[c].fillna("").astype(str)
        cat_test[c] = cat_test[c].fillna("").astype(str)
    cat = CatBoostRegressor(iterations=200, depth=6, learning_rate=0.05, loss_function="RMSE", random_seed=SEED, verbose=False, allow_writing_files=False)
    cat.fit(cat_train, y_train, cat_features=cat_cols)
    record("CatBoost", cat.predict(cat_test))
    return pd.DataFrame(results).sort_values("mae"), predictions


def build_cp_sat(df):
    source = df[(df["anio"] == 2026) & df["docente"].astype(bool)].copy()
    central_agg = (
        source.groupby("clave_materia", as_index=False)
        .agg(asignatura=("asignatura", "first"), demanda=("matricula_sintetica_central", "sum"), docentes=("docente", lambda s: sorted(set(x for x in s if x))))
        .sort_values("demanda", ascending=False)
        .head(8)
        .reset_index(drop=True)
    )
    selected = set(central_agg["clave_materia"])
    capacity = 35
    slots = ["L-MI 07:00-09:00", "L-MI 09:00-11:00", "L-MI 11:00-13:00", "L-MI 14:00-16:00", "L-MI 16:00-18:00", "M-J 07:00-09:00", "M-J 09:00-11:00", "M-J 11:00-13:00", "M-J 14:00-16:00", "M-J 16:00-18:00"]
    scenario_fields = {
        "Baja": "matricula_sintetica_baja",
        "Central": "matricula_sintetica_central",
        "Alta": "matricula_sintetica_alta",
    }
    all_schedules = []
    summaries = []
    for scenario, demand_field in scenario_fields.items():
        agg = (
            source[source["clave_materia"].isin(selected)]
            .groupby("clave_materia", as_index=False)
            .agg(asignatura=("asignatura", "first"), demanda=(demand_field, "sum"), docentes=("docente", lambda s: sorted(set(x for x in s if x))))
        )
        sections = []
        for row in agg.itertuples():
            n = max(1, math.ceil(row.demanda / capacity))
            for k in range(n):
                sections.append({"materia": row.clave_materia, "asignatura": row.asignatura, "seccion": k + 1, "demanda_total": int(row.demanda), "docentes": row.docentes})

        model = cp_model.CpModel()
        teachers = sorted({t for s in sections for t in s["docentes"]})
        availability = {}
        for t in teachers:
            scored = sorted(range(len(slots)), key=lambda j: stable_effect(f"{t}|{j}", 1.0))
            availability[t] = set(scored[:7])
        x = {}
        for i, sec in enumerate(sections):
            feasible = []
            for t in sec["docentes"]:
                for j in availability[t]:
                    var = model.new_bool_var(f"x_{scenario}_{i}_{teachers.index(t)}_{j}")
                    x[(i, t, j)] = var
                    feasible.append(var)
            model.add(sum(feasible) == 1)
        for t in teachers:
            for j in range(len(slots)):
                vars_ = [v for (i2, t2, j2), v in x.items() if t2 == t and j2 == j]
                if vars_:
                    model.add(sum(vars_) <= 1)
            all_t = [v for (i2, t2, j2), v in x.items() if t2 == t]
            if all_t:
                model.add(sum(all_t) <= 4)
        for matter in {s["materia"] for s in sections}:
            ids = [i for i, s in enumerate(sections) if s["materia"] == matter]
            for j in range(len(slots)):
                vars_ = [v for (i2, t2, j2), v in x.items() if i2 in ids and j2 == j]
                if vars_:
                    model.add(sum(vars_) <= 1)
        model.minimize(sum(j * v for (i, t, j), v in x.items()))
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 15
        solver.parameters.num_search_workers = 4
        start = time.perf_counter()
        status = solver.solve(model)
        elapsed = time.perf_counter() - start
        status_name = solver.status_name(status)
        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            for i, sec in enumerate(sections):
                for (i2, t, j), var in x.items():
                    if i2 == i and solver.value(var):
                        all_schedules.append(
                            {
                                "escenario": scenario,
                                "asignatura": sec["asignatura"],
                                "clave_materia": sec["materia"],
                                "seccion": sec["seccion"],
                                "demanda_total": sec["demanda_total"],
                                "capacidad_paralelo": capacity,
                                "docente_id": "DOC-" + hashlib.sha256(norm(t).encode("utf-8")).hexdigest()[:8].upper(),
                                "franja": slots[j],
                                "disponibilidad_docente": "SINTETICA",
                                "estado_solver": status_name,
                            }
                        )
                        break
        total_demand = int(agg["demanda"].sum())
        total_capacity = len(sections) * capacity
        summaries.append(
            {
                "escenario": scenario,
                "demanda_total": total_demand,
                "paralelos": len(sections),
                "estado_solver": status_name,
                "uso_capacidad_pct": round(100 * total_demand / total_capacity, 2) if total_capacity else None,
                "tiempo_segundos": round(elapsed, 4),
                "materias": len(agg),
                "capacidad_paralelo": capacity,
            }
        )
    return pd.DataFrame(all_schedules), pd.DataFrame(summaries)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    base = add_simulation(extract_focus())
    metrics, preds = evaluate_models(base)
    schedule, scenario_results = build_cp_sat(base)
    public_base = base.drop(columns=["docente"])
    public_base.to_csv(OUT / "base_consolidada.csv", index=False, encoding="utf-8-sig")
    metrics.to_csv(OUT / "metricas_modelos.csv", index=False, encoding="utf-8-sig")
    preds.to_csv(OUT / "predicciones_2026.csv", index=False, encoding="utf-8-sig")
    schedule.to_csv(OUT / "prototipo_cp_sat.csv", index=False, encoding="utf-8-sig")
    scenario_results.to_csv(OUT / "resultados_escenarios.csv", index=False, encoding="utf-8-sig")
    def records(frame):
        return json.loads(frame.where(pd.notna(frame), None).to_json(orient="records", force_ascii=False))

    (OUT / "datos_workbook.json").write_text(
        json.dumps(
            {
                "base": records(public_base),
                "metricas": records(metrics),
                "predicciones": records(preds),
                "horario": records(schedule),
                "escenarios": records(scenario_results),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    summary = {
        "semilla": SEED,
        "alcance": "Hojas EMP y FEI; selección provisional para el prototipo",
        "registros": int(len(base)),
        "por_anio": {str(k): int(v) for k, v in base.groupby("anio").size().items()},
        "observados": int((base["origen_objetivo"] == "OBSERVADO").sum()),
        "sinteticos": int((base["origen_objetivo"] == "SINTETICO").sum()),
        "claves_baja_calidad": int((base["calidad_clave"] == "BAJA").sum()),
        "mejor_modelo_sintetico": metrics.iloc[0].to_dict(),
        "cp_sat": {
            "estado": scenario_results.loc[scenario_results["escenario"] == "Central", "estado_solver"].iloc[0],
            "materias": int(scenario_results["materias"].max()),
            "secciones": int(scenario_results.loc[scenario_results["escenario"] == "Central", "paralelos"].iloc[0]),
            "capacidad": int(scenario_results["capacidad_paralelo"].max()),
            "escenarios": records(scenario_results),
        },
    }
    (OUT / "resumen.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
