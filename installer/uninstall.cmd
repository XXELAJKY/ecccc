@echo off
rem Obal pre uninstall.ps1 (ExecutionPolicy Bypass + vyziadanie prav spravcu).
setlocal
set "HERE=%~dp0"
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath cmd.exe -Verb RunAs -Wait -ArgumentList '/c \"\"%~f0\" %*\"'"
  exit /b %errorlevel%
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%uninstall.ps1" %*
set RC=%errorlevel%
pause
exit /b %RC%
