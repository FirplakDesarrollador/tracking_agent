@echo off
REM Escribe en SAP lo revisado en el HUB (pide confirmacion SI)
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -u aplicar_sodimac.py %*
pause
