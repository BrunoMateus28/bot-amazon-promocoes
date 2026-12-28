@echo off
setlocal
cd /d "C:\Users\ferag\OneDrive\Documents\bot-amazon-promocoes"
set PYTHONUTF8=1
set PYTHONUNBUFFERED=1
if not exist ".venv\Scripts\python.exe" (
    echo ERRO: ambiente .venv nao encontrado.
    exit /b 9009
)
".venv\Scripts\python.exe" -u render.py
exit /b %ERRORLEVEL%
