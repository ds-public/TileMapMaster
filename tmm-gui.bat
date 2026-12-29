@echo off
setlocal
rem For people. Pass a project folder, or nothing to choose one.
if exist "%~dp0.venv\Scripts\python.exe" set "PATH=%~dp0.venv\Scripts;%PATH%"
python -c "import sys; sys.exit(0)" >nul 2>&1
if errorlevel 1 goto not_found
rem Files in the current folder must not be imported instead of the tool.
set "PYTHONSAFEPATH=1"
set "PYTHONPATH=%~dp0."
rem pythonw.exe shows no error, so check the environment first.
python -m tile_map_master.gui --check
if errorlevel 1 goto failed
start "" pythonw -m tile_map_master.gui %*
exit /b 0

:not_found
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\find_python.ps1"
pause
exit /b 9009

:failed
pause
exit /b 1
