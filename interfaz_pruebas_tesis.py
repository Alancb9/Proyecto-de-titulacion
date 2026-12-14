"""Lanzador local de los experimentos de la tesis."""

from ctypes import create_unicode_buffer, windll
from datetime import datetime
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from tempfile import mkdtemp
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from exportar_horarios_excel import RESULT_NAME, export as export_schedule


def desktop_directory():
    desktop = create_unicode_buffer(260)
    # CSIDL_DESKTOPDIRECTORY also follows Windows' Desktop folder redirection.
    status = windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, desktop)
    return Path(desktop.value) if status == 0 else Path.home() / "Desktop"


ROOT = Path(__file__).resolve().parent
DESKTOP_PROJECT = Path(os.environ.get("TESIS_CARPETA", desktop_directory() / "Tesis - Emprendimiento"))
RUNS = DESKTOP_PROJECT / "Resultados" / "mis_ejecuciones_tesis"
EMP_INPUT = DESKTOP_PROJECT / "Excel originales" / "Emprendimiento"
EMP_2024_CORRECTED = DESKTOP_PROJECT / "Excel corregidos" / "Planificación Académica_Extraord_2024_corregida.xlsx"
NEW_PERIOD_TEMPLATE = ROOT / "plantillas" / "Plantilla_planificacion_nuevo_periodo.xlsx"
PROJECT_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
WORKER_PYTHON = str(PROJECT_PYTHON) if PROJECT_PYTHON.is_file() else os.environ.get("TESIS_PYTHON") or sys.executable
WORKBOOK_TESTS = {"emp_horarios", "emp_curriculo", "emp_seis_materias"}
PLANNING_TESTS = {*WORKBOOK_TESTS, "emp_nuevo_periodo", "horarios"}
REVIEW_SECONDS = 10
PROGRESS_PREFIX = "[Progreso] "
TESTS = {
    "emp_nuevo_periodo": ("Planificar un nuevo periodo", "Elige el año y carga un Excel de proyección, cupos y disponibilidad docente.", "horario_resultante.csv"),
    "emp_seis_materias": ("Planificar materias base", "Usa los datos dummy guardados, reentrena los modelos y genera los horarios.", "horario_resultante.csv"),
    "emp_curriculo": ("Ensayo anterior de ocho materias", "Entrena con datos de 2016 a 2025, evalúa con la prueba simulada de 2026 y genera los horarios.", "horario_resultante.csv"),
    "emp_prediccion": ("Entrenar con 488 registros", "Compara 305 y 488 registros con la misma prueba simulada de 2026.", "comparacion_modelos_EMP.csv"),
    "emp_horarios": ("Planificar horarios con CP-SAT", "Lee los cuatro Excel de Emprendimiento y comprueba los escenarios de horarios.", "escenarios_bajo_central_alto.csv"),
    "original": ("Experimento original", "Reconstruye la base desde los cuatro Excel y repite la evaluación original.", "resumen.json"),
    "claves": ("Claves incompletas", "Compara ambos entrenamientos sobre las mismas filas de 2026.", "sensibilidad_modelos.csv"),
    "matricula": ("Última matrícula observada", "Compara los modelos con los grupos equivalentes de 2023.", "comparacion_ultima_matricula.csv"),
    "horarios": ("Escenarios CP-SAT", "Comprueba la factibilidad con cambios de demanda y disponibilidad.", "escenarios_CP_SAT.csv"),
}


def run_test(test, output, source=None, year=None, period=None, seats=None):
    if test == "emp_seis_materias":
        from simular_seis_materias_EMP import main

        main(["--entrada", str(source or EMP_INPUT), "--excel-2024-corregido", str(EMP_2024_CORRECTED),
              "--datos-guardados", str(DESKTOP_PROJECT / "Resultados" / "seis_materias_EMP"), "--salida", str(output)])
        return

    if test == "emp_nuevo_periodo":
        from planificar_nuevo_periodo_EMP import main

        if source is None or year is None or period is None or seats is None:
            raise ValueError("Se requieren el archivo Excel, el año, el periodo y los cupos del nuevo periodo.")
        main(["--anio", str(year), "--periodo", period, "--cupos", str(seats), "--entrada", str(source), "--salida", str(output)])
        return

    if test == "emp_curriculo":
        from planificar_materias_base_EMP import main

        main(["--entrada", str(source or EMP_INPUT), "--excel-2024-corregido", str(EMP_2024_CORRECTED), "--salida", str(output)])
        return

    if test == "emp_prediccion":
        from entrenar_EMP_con_anios_simulados import main

        main(["--agregar-2016-2018", "--salida", str(output)])
        return

    if test == "emp_horarios":
        from regenerar_sinteticos_emprendimiento import main

        args = ["--salida", str(output)]
        if source is not None:
            args.extend(["--entrada", str(source)])
        main(args)
        return

    if test == "original":
        import prepare_synthetic_development as original

        original.OUT = output
        original.main()
        return

    import ampliar_pruebas_tesis as experiments

    experiments.OUT = output
    if test == "horarios":
        print(PROGRESS_PREFIX + "Cargando la base del ensayo original.", flush=True)
    available_bases = sorted(RUNS.glob("*_original_*/base_consolidada.csv"), reverse=True)
    if not available_bases and not experiments.SOURCE.is_file():
        raise FileNotFoundError("Ejecuta primero Experimento original para generar la base consolidada.")
    base = experiments.load_base(available_bases[0] if available_bases else experiments.SOURCE)
    if test == "horarios":
        print(PROGRESS_PREFIX + "CP-SAT está comprobando los escenarios de demanda y disponibilidad.", flush=True)
        experiments.stress_test(base)
    else:
        experiments.comparison(base, only=test)


class PlanningProgress:
    def __init__(self, parent, title, open_result):
        self.window = tk.Toplevel(parent, background="#F2F5FA")
        self.window.title("Progreso de la planificación")
        self.window.transient(parent)
        self.window.resizable(False, False)
        self.started = monotonic()
        self.review_started = None
        self.timer = None

        card = tk.Frame(self.window, bg="white", padx=24, pady=20, highlightbackground="#DCE4F0", highlightthickness=1)
        card.pack(fill="both", padx=14, pady=14)
        tk.Label(card, text=title, bg="white", fg="#142E50", font=("Segoe UI", 16, "bold"),
                 wraplength=465, justify="left").pack(anchor="w")
        self.stage = tk.Label(card, text="Preparando la ejecución…", bg="white", fg="#1A4B87",
                              font=("Segoe UI", 11, "bold"), wraplength=465, justify="left")
        self.stage.pack(anchor="w", pady=(12, 8))
        self.bar = tk.Canvas(card, width=465, height=10, bg="#E7EEF8", highlightthickness=0)
        self.bar.pack(fill="x")
        self.fill = self.bar.create_rectangle(0, 0, 0, 10, fill="#286BDD", width=0)
        self.clock = tk.Label(card, bg="white", fg="#465B73", font=("Segoe UI", 9))
        self.clock.pack(anchor="w", pady=(8, 12))
        history_box = tk.Frame(card, bg="#F5F8FC")
        history_box.pack(fill="x")
        self.history = tk.Label(history_box, bg="#F5F8FC", fg="#314A65", font=("Segoe UI", 9),
                                wraplength=440, justify="left", anchor="nw", padx=12, pady=8)
        self.history.pack(fill="x")
        self.recent = []
        self.update_stage("Preparando la ejecución…")

        actions = tk.Frame(card, bg="white")
        actions.pack(fill="x", pady=(14, 0))
        self.close_button = ttk.Button(actions, text="Cerrar", command=self.window.destroy, state="disabled")
        self.close_button.pack(side="right")
        self.result_button = ttk.Button(actions, text="Abrir resultado", command=open_result, state="disabled")
        self.result_button.pack(side="right", padx=(0, 8))
        self.window.protocol("WM_DELETE_WINDOW", self.close_button.invoke)
        self.window.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.window.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.window.winfo_reqheight()) // 2
        self.window.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.window.deiconify()
        self.window.lift()
        self.tick()

    def update_stage(self, label):
        self.stage.configure(text=label)
        self.recent.append(label)
        self.recent = self.recent[-4:]
        self.history.configure(text="\n".join(self.recent))

    def tick(self):
        elapsed = monotonic() - self.started
        clock_text = f"Tiempo transcurrido: {int(elapsed)} s"
        width = self.bar.winfo_width()
        if self.review_started is None:
            chunk = width * 0.27
            left = (elapsed * 180) % (width + chunk) - chunk
            self.bar.coords(self.fill, max(0, left), 0, min(width, left + chunk), 10)
        else:
            review_elapsed = monotonic() - self.review_started
            self.bar.coords(self.fill, 0, 0, min(1, review_elapsed / REVIEW_SECONDS) * width, 10)
        self.clock.configure(text=clock_text)
        self.timer = self.window.after(50, self.tick)

    def begin_review(self):
        self.review_started = monotonic()
        self.update_stage("Preparando los resultados de la planificación…")

    def finish(self, succeeded):
        self.window.after_cancel(self.timer)
        self.clock.configure(text=f"Tiempo total: {int(monotonic() - self.started)} s")
        if succeeded:
            self.bar.coords(self.fill, 0, 0, self.bar.winfo_width(), 10)
            self.bar.itemconfigure(self.fill, fill="#16816D")
            self.update_stage("Planificación completada")
            self.result_button.configure(state="normal")
        else:
            self.bar.coords(self.fill, 0, 0, 0, 10)
            self.update_stage("La planificación falló. Revisa el registro en la ventana principal.")
        self.close_button.configure(state="normal")


class Launcher:
    def __init__(self, root):
        self.root = root
        self.events = Queue()
        self.buttons = []
        self.last_file = None
        self.last_folder = None
        self.progress = None
        root.title("Pruebas de la tesis")
        root.geometry("790x785")
        root.minsize(710, 710)
        root.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(root, padding=24)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Pruebas de planificación académica", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(panel, text="Selecciona una prueba. Cada ejecución guarda sus resultados en una carpeta propia.",
                  wraplength=620).pack(anchor="w", pady=(4, 16))
        for title, tests in (("Facultad de Emprendimiento", ("emp_nuevo_periodo", "emp_seis_materias", "emp_prediccion", "emp_horarios")),
                             ("Ensayos originales", ("emp_curriculo", "original", "claves", "matricula", "horarios"))):
            group = ttk.LabelFrame(panel, text=title, padding=(8, 4))
            group.pack(fill="x", pady=(0, 6))
            for test in tests:
                name, description, _ = TESTS[test]
                row = ttk.Frame(group)
                row.pack(fill="x", pady=4)
                button = ttk.Button(row, width=31, text=name, command=lambda key=test: self.start(key))
                button.pack(side="left")
                self.buttons.append(button)
                ttk.Label(row, text=description, wraplength=385).pack(side="left", padx=12)

        self.status = tk.StringVar(value="Elige una prueba para comenzar.")
        ttk.Label(panel, textvariable=self.status, wraplength=615).pack(anchor="w", pady=(14, 6))
        self.log = ScrolledText(panel, height=13, wrap="word", font=("Consolas", 10), state="disabled")
        self.log.pack(fill="both", expand=True)
        actions = ttk.Frame(panel)
        actions.pack(fill="x", pady=(10, 0))
        self.result = ttk.Button(actions, text="Abrir resultado", command=self.open_result, state="disabled")
        self.result.pack(side="left")
        self.folder = ttk.Button(actions, text="Abrir carpeta de la ejecución", command=self.open_folder, state="disabled")
        self.folder.pack(side="left", padx=8)
        ttk.Button(actions, text="Abrir plantilla del nuevo periodo", command=self.open_template).pack(side="left")

    def write(self, text, clear=False):
        self.log.configure(state="normal")
        if clear:
            self.log.delete("1.0", "end")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self, test):
        name, _, filename = TESTS[test]
        if test in PLANNING_TESTS:
            filename = RESULT_NAME
        source = None
        parameters = ()
        if test == "emp_nuevo_periodo":
            year = simpledialog.askinteger("Nuevo periodo", "Año que deseas planificar", parent=self.root,
                                           initialvalue=datetime.now().year + 1, minvalue=2000, maxvalue=9999)
            if year is None:
                return
            period = simpledialog.askstring("Periodo académico", "Periodo tal como aparece en la columna B de EMP",
                                            parent=self.root, initialvalue="PAE 1")
            if not period or not period.strip():
                return
            seats = simpledialog.askinteger("Cupo por paralelo", "Cupo máximo de estudiantes por paralelo",
                                            parent=self.root, initialvalue=35, minvalue=1)
            if seats is None:
                return
            source = filedialog.askopenfilename(parent=self.root, title="Selecciona el Excel del nuevo periodo",
                                                initialdir=DESKTOP_PROJECT if DESKTOP_PROJECT.is_dir() else Path.home(),
                                                filetypes=[("Excel", "*.xlsx")])
            if not source:
                return
            parameters = (str(year), period.strip(), str(seats))
        if test in WORKBOOK_TESTS:
            source = filedialog.askdirectory(
                parent=self.root, title="Selecciona la carpeta con los cuatro Excel de Emprendimiento",
                initialdir=EMP_INPUT if EMP_INPUT.is_dir() else Path.home() / "Downloads", mustexist=True,
            )
            if not source:
                return
        try:
            RUNS.mkdir(parents=True, exist_ok=True)
            prefix = datetime.now().strftime("%Y-%m-%d_%H%M%S") + f"_{test}_"
            output = Path(mkdtemp(prefix=prefix, dir=RUNS))
        except OSError as error:
            messagebox.showerror("Carpeta de resultados", str(error))
            return
        self.last_folder = output
        self.last_file = None
        for button in [*self.buttons, self.result, self.folder]:
            button.configure(state="disabled")
        self.status.set(f"Ejecutando {name}…")
        self.write(f"{name}\n\n", clear=True)
        if self.progress and self.progress.window.winfo_exists():
            self.progress.window.destroy()
        self.progress = PlanningProgress(self.root, name, self.open_result) if test in PLANNING_TESTS else None
        Thread(target=self.worker, args=(test, output, filename, source, parameters), daemon=True).start()
        self.root.after(100, self.poll)

    def worker(self, test, output, filename, source, parameters):
        command = [WORKER_PYTHON, "-u", str(Path(__file__).resolve()), "--ejecutar", test, str(output)]
        if source:
            command.append(source)
        command.extend(parameters)
        try:
            with subprocess.Popen(
                command,
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                creationflags=subprocess.CREATE_NO_WINDOW,
            ) as process:
                for line in process.stdout:
                    self.events.put(("line", line))
                result = output / filename
                succeeded = process.wait() == 0 and result.is_file()
            self.events.put(("done", result if succeeded else None))
        except OSError as error:
            self.events.put(("line", f"{error}\n"))
            self.events.put(("done", None))

    def poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                self.root.after(100, self.poll)
                return
            if kind == "line":
                if value.startswith(PROGRESS_PREFIX):
                    stage = value[len(PROGRESS_PREFIX):].strip()
                    if self.progress:
                        self.progress.update_stage(stage)
                    self.write(stage + "\n")
                else:
                    self.write(value)
                continue
            if self.progress and value:
                self.status.set("Preparando los resultados de la planificación…")
                self.progress.begin_review()
                self.root.after(REVIEW_SECONDS * 1000, self.finish, value)
            else:
                self.finish(value)
            return

    def finish(self, result):
        self.last_file = result
        self.status.set("Prueba completada." if result else "La prueba falló. Revisa el mensaje de la ejecución.")
        for button in self.buttons:
            button.configure(state="normal")
        self.folder.configure(state="normal")
        if result:
            self.result.configure(state="normal")
        if self.progress:
            self.progress.finish(bool(result))

    def open_result(self):
        self.open_path(self.last_file)

    def open_folder(self):
        self.open_path(self.last_folder)

    def open_template(self):
        from exportar_horarios_excel import create_template

        try:
            if not NEW_PERIOD_TEMPLATE.is_file():
                create_template(NEW_PERIOD_TEMPLATE)
            self.open_path(NEW_PERIOD_TEMPLATE)
        except OSError as error:
            messagebox.showerror("No se pudo crear la plantilla", str(error))

    def open_path(self, path):
        try:
            os.startfile(path)
        except OSError as error:
            messagebox.showerror("No se pudo abrir", str(error))

    def close(self):
        if self.buttons[0].instate(["disabled"]):
            messagebox.showinfo("Prueba en curso", "Espera a que termine la ejecución para cerrar la ventana.")
            return
        self.root.destroy()


if __name__ == "__main__":
    if Path(sys.executable).absolute() != Path(WORKER_PYTHON).absolute():
        sys.exit(subprocess.call([WORKER_PYTHON, str(Path(__file__).resolve()), *sys.argv[1:]]))

    if len(sys.argv) >= 2 and sys.argv[1] == "--ejecutar":
        if len(sys.argv) not in (4, 5, 8) or sys.argv[2] not in TESTS:
            sys.exit("Uso: --ejecutar prueba carpeta_resultados [entrada [año periodo cupos]]")
        output = Path(sys.argv[3])
        output.mkdir(parents=True, exist_ok=True)
        try:
            test = sys.argv[2]
            run_test(test, output, *sys.argv[4:])
            if test in PLANNING_TESTS:
                print(PROGRESS_PREFIX + "Organizando horarios y cupos en Excel.", flush=True)
                export_schedule(output)
        except (OSError, ValueError, RuntimeError) as error:
            print(error, file=sys.stderr)
            sys.exit(1)
    else:
        root = tk.Tk()
        Launcher(root)
        root.mainloop()
