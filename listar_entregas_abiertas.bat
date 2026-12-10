@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" listar_entregas_abiertas.py
) else (
    python listar_entregas_abiertas.py
)
