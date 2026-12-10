@echo off
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -c "import pypdf, PIL, rapidocr_onnxruntime" 2>nul || "%PY%" -m pip install -q pypdf pillow rapidocr_onnxruntime
"%PY%" -u revisar_pods.py 93652
pause
