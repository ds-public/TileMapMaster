@echo off
setlocal
python -c "import sys; sys.exit(0)" >nul 2>&1
if errorlevel 1 (
    "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Tools\find_python.ps1"
    exit /b 9009
)
python "%~dp0tilemapmaster_gui.py" %*
exit /b %errorlevel%
