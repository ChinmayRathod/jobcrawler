@echo off
setlocal EnableExtensions DisableDelayedExpansion
if not "%~2"=="" goto usage
if "%~1"=="" goto stop
if /I "%~1"=="--no-pause" goto stop
goto usage

:stop
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop-app.ps1"
set "JOBSCOUT_STOP_RESULT=%ERRORLEVEL%"
echo.
if /I not "%~1"=="--no-pause" pause
exit /b %JOBSCOUT_STOP_RESULT%

:usage
echo Usage: stop-app.bat [--no-pause]
exit /b 2
