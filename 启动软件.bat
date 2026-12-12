@echo off
cd /d "%~dp0"
title Power Analyzer
python -c "from importlib.util import find_spec; import sys; sys.exit(any(find_spec(name) is None for name in ('customtkinter', 'matplotlib', 'numpy', 'requests', 'PIL')))" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Missing dependencies, installing...
    python -m pip install -r requirements.txt
    if errorlevel 1 exit /b 1
)
echo [INFO] Starting Power Analyzer...
python -X utf8 main.py
if errorlevel 1 pause
