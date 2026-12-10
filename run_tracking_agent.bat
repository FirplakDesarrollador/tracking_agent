@echo off
REM Punto de entrada para Windows Task Scheduler.
REM Ajusta la ruta del venv si no usas ".venv" dentro de tracking_agent.

cd /d "%~dp0"

set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe

REM pypdf/pillow/rapidocr: leer los escaneos de POD (OCR local del numero de remision y del recibo)
"%PY%" -c "import pypdf, PIL, rapidocr_onnxruntime" 2>nul || "%PY%" -m pip install -q pypdf pillow rapidocr_onnxruntime

"%PY%" main.py
