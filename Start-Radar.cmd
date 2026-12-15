@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
python radar.py serve --open
if errorlevel 1 pause
