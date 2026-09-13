@echo off
cd /d "%~dp0"
title Power Analyzer
python -c "import customtkinter, matplotlib, numpy, requests" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Missing dependencies, installing...
    pip install customtkinter matplotlib numpy requests openpyxl pystray Pillow -q
)
echo [INFO] Starting Power Analyzer...
python -X utf8 main.py
pause
