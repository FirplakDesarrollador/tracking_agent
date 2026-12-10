@echo off
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -c "import pypdf, PIL" 2>nul || "%PY%" -m pip install -q pypdf pillow
"%PY%" -u revisar_fecha_ret_pod.py 93652
pause
