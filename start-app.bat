@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0"
if errorlevel 1 goto folder_failure

if not exist "backend\pyproject.toml" goto missing_project
if exist ".venv\Scripts\python.exe" goto check_environment
if exist ".venv" goto invalid_environment

rem CALL also supports Python installations exposed through a .bat/.cmd shim.
call py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 (
    set "JOBSCOUT_PYTHON=py -3"
    goto create_environment
)
call python -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 (
    set "JOBSCOUT_PYTHON=python"
    goto create_environment
)
echo Python 3.11 or newer was not found.
echo Install Python from https://www.python.org/downloads/windows/
echo Then close this window and double-click start-app.bat again.
goto failure

:create_environment
echo Creating the Python environment. This is needed only once.
call %JOBSCOUT_PYTHON% -m venv ".venv"
if errorlevel 1 goto failure

:check_environment
".venv\Scripts\python.exe" -c "import sys; from pathlib import Path; raise SystemExit(sys.version_info < (3, 11) or Path(sys.prefix).resolve() != Path('.venv').resolve())" >nul 2>&1
if errorlevel 1 goto invalid_environment
".venv\Scripts\python.exe" -c "import jobcrawler, jobcrawler.web; from pathlib import Path; assert Path(jobcrawler.__file__).resolve().parent == Path('backend/src/jobcrawler').resolve()" >nul 2>&1
if errorlevel 1 goto install_dependencies
".venv\Scripts\python.exe" -m pip check >nul 2>&1
if errorlevel 1 goto install_dependencies
goto launch

:install_dependencies
echo Installing Job Scout and its dependencies. Internet access is needed for setup.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e ".\backend"
if errorlevel 1 goto failure

:launch
echo.
echo Starting Job Scout. The browser will open automatically.
echo Keep this window open and the computer awake for scheduled checks.
echo To stop, press Ctrl+C or double-click stop-app.bat.
echo.
".venv\Scripts\python.exe" -m jobcrawler.web --open-browser %*
if errorlevel 1 goto failure
popd
exit /b 0

:invalid_environment
echo The .venv folder is incomplete, uses an older Python, or came from another location.
echo Close Job Scout, rename .venv to .venv-old, and run this launcher again.
echo Keep the data folder: it contains your saved jobs and settings.
goto failure

:missing_project
echo The backend folder is missing. Extract or copy the whole project before starting it.
goto failure

:folder_failure
echo Could not open the Job Scout folder. Extract the project to a writable local folder.
pause
exit /b 1

:failure
echo.
echo Job Scout could not start. See the message above.
pause
popd
exit /b 1
