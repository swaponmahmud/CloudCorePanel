@echo off
setlocal
cd /d "%~dp0"
title Cloud Core Panel
if defined CCP_PYTHON goto ready
if exist "%ProgramFiles%\Python312\python.exe" set "CCP_PYTHON=%ProgramFiles%\Python312\python.exe"
if defined CCP_PYTHON goto ready
if exist "C:\laragon\bin\python\python-3.13\python.exe" set "CCP_PYTHON=C:\laragon\bin\python\python-3.13\python.exe"
if not defined CCP_PYTHON set "CCP_PYTHON=python.exe"
:ready
set "CCP_CHECK="
if /I "%~1"=="--check" set "CCP_CHECK=--check"
"%CCP_PYTHON%" -I "%~dp0launch.py" %CCP_CHECK%
if errorlevel 1 (
  echo.
  echo Startup failed. See README.md for requirements and configuration.
  if defined CCP_CHECK exit /b 1
  pause
)
endlocal
