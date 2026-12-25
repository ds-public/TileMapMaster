@echo off
rem Double-click launcher for the GUI. See Documents/Environment.md, chapter 2.
setlocal
set "SCRIPTS=%~dp0.venv\Scripts"
if not exist "%SCRIPTS%\pythonw.exe" goto path
"%SCRIPTS%\python.exe" "%~dp0tilemapmaster_gui.py" --check
if errorlevel 1 goto failed
start "" "%SCRIPTS%\pythonw.exe" "%~dp0tilemapmaster_gui.py"
exit /b 0

:path
call "%~dp0tilemapmaster_gui.cmd"
if errorlevel 1 goto failed
exit /b 0

:failed
set "STATUS=%errorlevel%"
pause
exit /b %STATUS%
