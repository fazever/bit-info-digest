@echo off
cd /d "%~dp0"
set "PYTHON_EXE=python"
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
echo Opening Edge for WeRead QR login...
"%PYTHON_EXE%" -m src.main --weread-login
pause
