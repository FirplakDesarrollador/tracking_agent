@echo off
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" consultar_transito.py > consultar_transito_salida.txt 2>&1
type consultar_transito_salida.txt
pause
