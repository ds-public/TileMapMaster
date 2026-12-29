@echo off
setlocal
rem For AI. For people, use tmm-gui.bat.
if exist "%~dp0.venv\Scripts\python.exe" set "PATH=%~dp0.venv\Scripts;%PATH%"
python -c "import sys; sys.exit(0)" >nul 2>&1
if errorlevel 1 goto not_found
rem Files in the current folder must not be imported instead of the tool.
set "PYTHONSAFEPATH=1"
set "PYTHONPATH=%~dp0."
python -m tile_map_master %*
exit /b %errorlevel%

:not_found
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\find_python.ps1"
exit /b 9009
