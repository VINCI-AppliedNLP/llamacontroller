@echo off 
net session >nul 2>&1
if %errorLevel% neq 0 (
 powershell -Command "Start-Process '%~f0' -Verb RunAs"
 exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0queryid.ps1"
echo .
pause