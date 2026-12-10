@echo off
REM SOLO LECTURA: entregas abiertas de SODIMAC contra el HUB de proveedores -> revision_sodimac.csv
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
REM Playwright maneja el navegador Edge del equipo (se instala una sola vez)
"%PY%" -c "import playwright" 2>nul || "%PY%" -m pip install -q playwright
"%PY%" -u revisar_sodimac.py %*
pause
