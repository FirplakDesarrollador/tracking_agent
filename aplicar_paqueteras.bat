@echo off
REM Escribe en SAP lo revisado de OLA, Blu y SODIMAC: un solo plan y una sola confirmacion SI
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -u aplicar_paqueteras.py
pause
