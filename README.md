# Planificación académica

Aplicación de escritorio para preparar datos de demanda, comparar modelos de predicción y planificar paralelos con CP-SAT. Los ensayos predictivos usan XGBoost, CatBoost y métodos de referencia. El planificador de un periodo nuevo toma las proyecciones del Excel y genera un libro con los horarios, los cupos y la cobertura por materia.

## Instalación en Windows

Instala Python 3.12 con Tkinter. Desde PowerShell, en la carpeta del repositorio, ejecuta:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Abre `Abrir_pruebas_tesis.cmd` con doble clic.

## Planificar un nuevo periodo

1. Pulsa **Abrir plantilla del nuevo periodo** y guarda una copia para tu periodo.
2. Completa la hoja **EMP**. Escribe el año en `B9` y conserva los encabezados de la fila 11. Llena el periodo en **B**, el docente en **H**, el paralelo en **M**, la asignatura en **N**, los estudiantes proyectados en **R**, los días en **S** y el horario en **T**. Usa, por ejemplo, `Lunes y Miércoles` y `07h00 - 09h00`.
3. Pulsa **Planificar un nuevo periodo**. Indica año, periodo, cupo por paralelo y el Excel que preparaste.
4. Al terminar, pulsa **Abrir resultado** para consultar `Horario_resultante.xlsx`.

La interfaz guarda cada corrida en una carpeta bajo `Tesis - Emprendimiento\Resultados\mis_ejecuciones_tesis` del Escritorio. Para usar otra ubicación, define `TESIS_CARPETA` antes de abrir la aplicación.

## Repetir los ensayos de la tesis

Los registros académicos y las bases de los experimentos se administran localmente. Usa tus propios archivos autorizados.

- **Ensayo original:** coloca los cuatro Excel con sus hojas EMP y FEI en `datos\ensayo_original`. Los nombres esperados son `Planificación Académica_Extraord_2023.xlsx`, `Planificación Académica_Extraord_2024.xlsx`, `Planificación Académica_Extraord_2025.xlsx` y `Planificación Académica_Extraord_2026 _2_.xlsx`. También puedes indicar otra carpeta mediante `TESIS_EXCEL_ORIGINALES`. Ejecuta **Experimento original** antes de probar el filtro de claves, la referencia de matrícula o la disponibilidad docente.
- **Ensayos de Emprendimiento:** la interfaz pide la carpeta con los cuatro Excel y usa la copia `Excel corregidos\Planificación Académica_Extraord_2024_corregida.xlsx` dentro de `Tesis - Emprendimiento`. Los nombres de los archivos de entrada están definidos en `analizar_facultad_emprendimiento.py`.
- **Planificar materias base:** usa los archivos sintéticos guardados en `Tesis - Emprendimiento\Resultados\seis_materias_EMP`. Si necesitas preparar esos archivos por primera vez, usa `simular_seis_materias_EMP.py --help` y la opción `--regenerar-datos`. Indica esa carpeta en `--salida` y usa una ruta distinta en `--datos-guardados` para la preparación inicial.
- **Entrenar con 488 registros:** prepara primero la base de Emprendimiento con `regenerar_sinteticos_emprendimiento.py --entrada RUTA_DE_LOS_EXCEL`. El script guarda la base que usará el botón en `outputs\emprendimiento_base_regenerada`.

Las comparaciones de la tesis evalúan predicciones contra objetivos simulados. La planificación de un periodo nuevo usa la proyección que se ingresa en el Excel.
