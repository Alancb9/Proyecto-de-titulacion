@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" set "TESIS_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined TESIS_PYTHON set "TESIS_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%TESIS_PYTHON%" (
    echo No se encontro el entorno Python del proyecto.
    echo Ejecuta estos comandos en la carpeta del proyecto:
    echo   py -3.12 -m venv .venv
    echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)
"%TESIS_PYTHON%" "%~dp0interfaz_pruebas_tesis.py" %*
set "TESIS_EXIT=%errorlevel%"
if not "%TESIS_EXIT%"=="0" pause
exit /b %TESIS_EXIT%
