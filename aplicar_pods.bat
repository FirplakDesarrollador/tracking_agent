@echo off
REM Solo OLA y Blu (lo normal es aplicar_paqueteras.bat)
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -u aplicar_pods.py %*
pause
