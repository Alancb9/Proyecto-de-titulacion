"""Experimentos reproducibles sobre la base procesada del prototipo."""
from collections import Counter, defaultdict
from itertools import product
from math import ceil
from pathlib import Path

from prepare_synthetic_development import (
    SEED, cp_model, evaluate_models, norm, np, pd, stable_effect,
)

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "outputs/desarrollo_sintetico_20261205/base_consolidada.csv"
OUT = ROOT / "outputs/pruebas_adicionales_tesis"
MODELS = ["Promedio global", "Promedio histórico por materia", "Regresión Ridge",
          "Gradient Boosting", "XGBoost", "CatBoost"]
CAPACITY = 35
SLOTS = ("L-MI 07:00-09:00", "L-MI 09:00-11:00", "L-MI 11:00-13:00",
         "L-MI 14:00-16:00", "L-MI 16:00-18:00", "M-J 07:00-09:00",
         "M-J 09:00-11:00", "M-J 11:00-13:00", "M-J 14:00-16:00", "M-J 16:00-18:00")


def save(name, rows):
    pd.DataFrame(rows).to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8-sig", sep=";")


def errors(target, prediction):
    diff = np.asarray(prediction) - np.asarray(target)
    return {"MAE": np.abs(diff).mean(), "RMSE": np.sqrt(np.square(diff).mean())}


def comparison(base, *, only=None):
    full, pred = evaluate_models(base, round_predictions=False)
    test = base[base.anio.eq(2026)].set_index("id_registro")
    if only != "matricula":
        compare_filtered_train(base, full, pred, test)
    if only != "claves":
        compare_observed_enrollment(base, pred, test)


def compare_filtered_train(base, full, pred, test):
    filtered, clean_pred = evaluate_models(base, only_complete_train=True, round_predictions=False)
    keep = test.calidad_clave.eq("ALTA")
    audit = pd.DataFrame({
        "registros": base.groupby("anio").size(),
        "clave_incompleta": base.calidad_clave.eq("BAJA").groupby(base.anio).sum(),
    }).reset_index()
    audit["clave_completa"] = audit.registros - audit.clave_incompleta
    save("cobertura_claves", audit)
    for frame in (pred, clean_pred):
        assert list(frame.id_registro) == list(test.index)
    rows = []
    for label, fitted, metric in (("Todas las filas", pred, full), ("Solo claves completas", clean_pred, filtered)):
        n_train = int(metric.n_entrenamiento.iloc[0])
        for subset, mask in (("Todo 2026", np.ones(len(test), dtype=bool)), ("Claves completas 2026", keep.to_numpy())):
            for name in MODELS:
                rows.append({"entrenamiento": label, "prueba_sintetica": subset,
                             "n_entrenamiento": n_train, "n_prueba": int(mask.sum()), "modelo": name,
                             **errors(fitted.loc[mask, "objetivo_prototipo"], fitted.loc[mask, name])})
    save("sensibilidad_modelos", rows)
    print(audit.to_string(index=False))
    print(pd.DataFrame(rows).query('modelo == "XGBoost"').to_string(index=False))


def compare_observed_enrollment(base, pred, test):
    pred = pred.set_index("id_registro")
    reference = base[base.anio.isin([2023, 2026])].copy()
    for col in ("periodo", "carrera", "codigo_materia", "asignatura"):
        reference[col] = reference[col].map(norm)
    reference["periodo"] = reference.periodo.replace({
        "PAE 1": "PAE1", "INTERNATIONAL JANUARY TO APRIL": "INTL JAN TO APR",
    })
    keys = ["hoja", "periodo", "carrera", "codigo_materia", "asignatura"]
    valid = ~reference[keys].isin(["", "N/A", "NA", "-", "N.A."]).any(axis=1)
    reference = reference[valid]
    eligible = reference.assign(completa=reference.calidad_clave.eq("ALTA")).groupby(
        ["anio", *keys]).completa.transform("all")
    reference = reference[eligible]
    prev = reference[reference.anio.eq(2023)].groupby(keys).agg(
        ultima_matricula_observada=("matricula_observada", "sum"), filas_2023=("id_registro", "size"))
    future = reference[reference.anio.eq(2026)].join(pred[MODELS], on="id_registro")
    agg = future.groupby(keys).agg(
        objetivo_sintetico_2026=("objetivo_prototipo", "sum"),
        proyeccion_institucional=("cantidad_fuente", "sum"), filas_2026=("id_registro", "size"),
        **{name: (name, "sum") for name in MODELS})
    paired = agg.join(prev, how="inner").reset_index()
    save("coincidencias_2023_2026", paired)
    coverage = {"grupos_elegibles_2026": len(agg), "grupos_emparejados": len(paired),
                "filas_emparejadas_2026": int(paired.filas_2026.sum()), "filas_totales_2026": len(test)}
    comparison_rows = [{"modelo": name, **coverage, **errors(paired.objetivo_sintetico_2026, paired[name])}
                       for name in ["ultima_matricula_observada", "proyeccion_institucional", *MODELS]] if len(paired) else []
    save("cobertura_comparacion", [coverage])
    if comparison_rows:
        save("comparacion_ultima_matricula", comparison_rows)
    print(coverage, pd.DataFrame(comparison_rows).to_string(index=False))


def stress_test(base, *, demand_column_label="demanda_sintetica"):
    latest = base[base.anio.eq(2026) & base.docente_id.ne("")]
    selected = latest.groupby("clave_materia").matricula_sintetica_central.sum().nlargest(8).index
    latest = latest[latest.clave_materia.isin(selected)]
    teachers = sorted(latest.docente_id.unique())
    priority = {t: sorted(range(len(SLOTS)), key=lambda j: stable_effect(f"{SEED}|{t}|{j}", 1)) for t in teachers}
    results, demands, assignments, availability_rows = [], [], [], []
    for slots_per_teacher in (7, 6, 5, 4, 3, 2, 1):
        availability_rows.extend({"franjas_por_docente": slots_per_teacher, "docente": t, "franja": SLOTS[j]}
                                 for t in teachers for j in priority[t][:slots_per_teacher])
    for variation, slots_per_teacher in product((-10, 0, 10, 20, 30, 40), (7, 6, 5, 4, 3, 2, 1)):
        scenario = f"D{variation:+d}_F{slots_per_teacher}"
        model = cp_model.CpModel()
        per_teacher = defaultdict(list)
        by_teacher_slot = defaultdict(list)
        by_course_slot = defaultdict(list)
        choices, total, required = {}, 0, 0
        for course, group in latest.groupby("clave_materia"):
            demand = int(np.rint(group.matricula_sintetica_central * (1 + variation / 100)).sum())
            count = ceil(demand / CAPACITY)
            candidates = sorted(group.docente_id.unique())
            usable = len({slot for t in candidates for slot in priority[t][:slots_per_teacher]})
            bound = min(usable, len(candidates) * min(4, slots_per_teacher))
            demands.append({"escenario": scenario, "clave_materia": course, "asignatura": group.asignatura.iloc[0],
                            "demanda_sintetica": demand, "paralelos_requeridos": count, "docentes_candidatos": len(candidates),
                            "cota_paralelos_asignatura": bound, "faltante_minimo": max(0, count - bound)})
            total += demand
            required += count
            course_vars = []
            for t in candidates:
                for j in priority[t][:slots_per_teacher]:
                    var = model.new_bool_var(f"{course}|{t}|{j}")
                    choices[course, t, j] = var
                    course_vars.append(var)
                    per_teacher[t].append(var)
                    by_teacher_slot[t, j].append(var)
                    by_course_slot[course, j].append(var)
            model.add(sum(course_vars) == count)
        for group in (*by_teacher_slot.values(), *by_course_slot.values()):
            model.add_at_most_one(group)
        for group in per_teacher.values():
            model.add(sum(group) <= 4)
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = SEED
        solver.parameters.max_time_in_seconds = 5
        status = solver.solve(model)
        assigned = None
        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            chosen = [(c, t, j) for (c, t, j), v in choices.items() if solver.value(v)]
            assert len(chosen) == required
            assert len({(t, j) for _, t, j in chosen}) == required
            assert len({(c, j) for c, _, j in chosen}) == required
            assert max(Counter(t for _, t, _ in chosen).values()) <= 4
            assert Counter(c for c, _, _ in chosen) == Counter({
                d["clave_materia"]: d["paralelos_requeridos"] for d in demands if d["escenario"] == scenario
            })
            assigned = len(chosen)
            assignments.extend({"escenario": scenario, "clave_materia": c, "docente": t, "franja": SLOTS[j]} for c, t, j in chosen)
        blockers = sum(d["faltante_minimo"] > 0 for d in demands if d["escenario"] == scenario)
        results.append({"escenario": scenario, "variacion_demanda_pct": variation, "franjas_por_docente": slots_per_teacher,
                        "demanda_sintetica": total, "paralelos_requeridos": required, "paralelos_asignados": assigned,
                        "estado": solver.status_name(status), "asignaturas_con_cota_insuficiente": blockers,
                        "tiempo_segundos": round(solver.wall_time, 6)})
    save("escenarios_CP_SAT", pd.DataFrame(results).rename(columns={"demanda_sintetica": demand_column_label}))
    save("demanda_simulada_por_asignatura", pd.DataFrame(demands).rename(columns={"demanda_sintetica": demand_column_label}))
    save("horarios_factibles", assignments)
    save("disponibilidad_simulada", availability_rows)
    print(pd.DataFrame(results).pivot(index="variacion_demanda_pct", columns="franjas_por_docente", values="estado"))
    print(pd.DataFrame(results).estado.value_counts())


def load_base(path=SOURCE):
    base = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype={"codigo_materia": str})
    for col in ("hoja", "periodo", "carrera", "codigo_materia", "asignatura", "clave_materia", "docente_id"):
        base[col] = base[col].fillna("")
    assert len(base) == 565 and base.id_registro.is_unique
    return base


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    base = load_base()
    comparison(base)
    stress_test(base)
