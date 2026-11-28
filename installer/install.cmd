@echo off
rem Router Monitor - instalator pre Windows (Server 2019/2022/2025, Windows 10/11).
rem Spusti install.ps1 s ExecutionPolicy Bypass; ak nie su admin prava, vyziada si ich (UAC).
rem Priklad: install.cmd -Hostname epacs-monitor.example.local -Port 8448
setlocal
set "HERE=%~dp0"
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Instalator potrebuje prava spravcu - vyziadam ich...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath cmd.exe -Verb RunAs -Wait -ArgumentList '/c \"\"%~f0\" %*\"'"
  exit /b %errorlevel%
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%install.ps1" %*
set RC=%errorlevel%
if not "%RC%"=="0" echo.& echo Instalacia skoncila chybou (kod %RC%). Pozri log v %%TEMP%%\routermon-install.log
pause
exit /b %RC%
