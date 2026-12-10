@echo off
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" exportar_entregas_detalle.py > exportar_entregas_detalle_salida.txt 2>&1
type exportar_entregas_detalle_salida.txt
pause
