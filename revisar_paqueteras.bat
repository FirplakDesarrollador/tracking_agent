@echo off
REM SOLO LECTURA. Revision de TODAS las paqueteras: OLA, Blu y SODIMAC (HUB). Despues: aplicar_paqueteras.bat
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -c "import pypdf, PIL, rapidocr_onnxruntime" 2>nul || "%PY%" -m pip install -q pypdf pillow rapidocr_onnxruntime
"%PY%" -c "import playwright" 2>nul || "%PY%" -m pip install -q playwright
echo ===== 1/2 OLA y Blu: estados y remisiones (POD) =====
"%PY%" -u revisar_pods.py
echo.
echo ===== 2/2 SODIMAC: HUB de proveedores (Envia, DIC y Aviso de Recibo) =====
"%PY%" -u revisar_sodimac.py
echo.
echo Revision terminada: revision_pods.csv y revision_sodimac.csv
pause
