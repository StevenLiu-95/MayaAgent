@echo off
REM Locate mayapy.exe and set PYEXE in the CALLER's environment.
REM Do not enable setlocal — a setlocal here would discard PYEXE on return.
REM Usage: call find_mayapy.bat [version]
REM "all" and an empty version search every known release.
set "PYEXE="
set "PREFER=%~1"
if /I "%PREFER%"=="all" set "PREFER="

if defined MAYA_AGENT_MAYAPY_ROOTS (
  for %%R in ("%MAYA_AGENT_MAYAPY_ROOTS:;=" "%") do (
    if not defined PYEXE if exist "%%~R\bin\mayapy.exe" set "PYEXE=%%~R\bin\mayapy.exe"
    if not defined PYEXE if exist "%%~R\mayapy.exe" set "PYEXE=%%~R\mayapy.exe"
  )
)

if defined PREFER call :FIND_ONE %PREFER%
for %%V in (2026 2025 2024 2023 2022 2020) do (
  if not defined PYEXE call :FIND_ONE %%V
)
exit /b 0

:FIND_ONE
set "V=%~1"
if defined PYEXE goto :EOF
call :FIND_REG %V%
if defined PYEXE goto :EOF
if exist "%ProgramFiles%\Autodesk\Maya%V%\bin\mayapy.exe" (
  set "PYEXE=%ProgramFiles%\Autodesk\Maya%V%\bin\mayapy.exe"
  goto :EOF
)
if exist "%ProgramFiles(x86)%\Autodesk\Maya%V%\bin\mayapy.exe" (
  set "PYEXE=%ProgramFiles(x86)%\Autodesk\Maya%V%\bin\mayapy.exe"
  goto :EOF
)
if exist "C:\Program Files\Autodesk\Maya%V%\bin\mayapy.exe" (
  set "PYEXE=C:\Program Files\Autodesk\Maya%V%\bin\mayapy.exe"
  goto :EOF
)
if exist "D:\Program Files\Autodesk\Maya%V%\bin\mayapy.exe" (
  set "PYEXE=D:\Program Files\Autodesk\Maya%V%\bin\mayapy.exe"
  goto :EOF
)
if exist "D:\LAS\LAD\Maya\Program\%V%\Maya%V%\bin\mayapy.exe" (
  set "PYEXE=D:\LAS\LAD\Maya\Program\%V%\Maya%V%\bin\mayapy.exe"
  goto :EOF
)
goto :EOF

:FIND_REG
set "V=%~1"
if defined PYEXE goto :EOF
set "REGLOC="
for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\Autodesk\Maya\%V%\Setup\InstallPath" /v MAYA_INSTALL_LOCATION 2^>nul') do (
  if /I "%%A"=="REG_SZ" set "REGLOC=%%B"
)
if not defined REGLOC goto :EOF
if "%REGLOC:~-1%"=="\" set "REGLOC=%REGLOC:~0,-1%"
if exist "%REGLOC%\bin\mayapy.exe" set "PYEXE=%REGLOC%\bin\mayapy.exe"
goto :EOF
