@echo off
setlocal
rem Use the first Python on PATH. Do not write its location here.
set "TMM_FOUND="
for /f "delims=" %%P in ('%SystemRoot%\System32\where.exe $PATH:python 2^>nul') do if not defined TMM_FOUND set "TMM_FOUND=%%P"
if not defined TMM_FOUND goto not_found
echo Python on PATH: "%TMM_FOUND%"

call "%TMM_FOUND%" -I -c "import sys" >nul 2>&1
if not "%ERRORLEVEL%"=="0" goto not_found
call "%TMM_FOUND%" -I -c "import sys; print('Python in use:', sys.version.split()[0], sys.executable)"
call "%TMM_FOUND%" -I -c "import sys; sys.exit(sys.version_info < (3, 15))"
if not "%ERRORLEVEL%"=="0" goto too_old

call "%TMM_FOUND%" "%~dp0tools\setup_env.py" %*
set "TMM_CODE=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %TMM_CODE%

:not_found
echo WARNING: Python could not be started from PATH.
goto guide

:too_old
echo WARNING: Python on PATH is too old.

:guide
echo Python 3.15 or later is required. Install it from https://www.python.org/, add it to PATH, and run setup.bat again.
if "%~1"=="" pause
exit /b 1
