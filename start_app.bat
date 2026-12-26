@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "run_app.py"
    exit /b 0
)

if exist "%~dp0..\.venv\Scripts\pythonw.exe" (
    start "" "%~dp0..\.venv\Scripts\pythonw.exe" "run_app.py"
    exit /b 0
)

where pythonw >nul 2>nul
if %errorlevel% == 0 (
    start "" pythonw "run_app.py"
    exit /b 0
)

echo [ERROR] Python runtime not found. Please install dependencies with: pip install -r requirements.txt
pause
