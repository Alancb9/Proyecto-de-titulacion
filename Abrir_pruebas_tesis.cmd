@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "%~dp0interfaz_pruebas_tesis.py"
) else (
    python.exe "%~dp0interfaz_pruebas_tesis.py"
)
if errorlevel 1 pause
