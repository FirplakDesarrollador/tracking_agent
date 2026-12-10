@echo off
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -c "import pypdf, PIL" 2>nul || "%PY%" -m pip install -q pypdf pillow
"%PY%" -u prueba_escritura_sap.py 92860 93652
pause
