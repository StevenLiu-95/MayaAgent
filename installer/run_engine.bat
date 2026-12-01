@echo off
REM Called by Inno Setup — finds mayapy and runs install_engine.py
REM Inno must launch this with CmdExecParams (/S /C plus one extra quote
REM pair). Paths in %* are already quoted by MayaAgent.iss.
setlocal EnableExtensions
set "APP_ROOT=%~dp0.."
for %%I in ("%~dp0..") do set "APP_ROOT=%%~fI"

set "PYEXE="
call "%APP_ROOT%\scripts\find_mayapy.bat"
if not defined PYEXE where python >nul 2>&1 && for /f "delims=" %%P in ('where python') do (
  if not defined PYEXE set "PYEXE=%%P"
)

if not defined PYEXE (
  echo [Maya Agent] ERROR: mayapy / python not found.
  echo Install Maya first, or set MAYA_AGENT_MAYAPY_ROOTS.
  exit /b 1
)

echo [Maya Agent] interpreter: %PYEXE%
echo [Maya Agent] app root: %APP_ROOT%
"%PYEXE%" "%APP_ROOT%\scripts\install_engine.py" --project-root "%APP_ROOT%" %*
exit /b %ERRORLEVEL%
