@echo off
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -c "import pypdf" 2>nul || "%PY%" -m pip install -q pypdf
"%PY%" -u probar_scraper_ola.py
pause
