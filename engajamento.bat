@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if exist "venv\Scripts\activate.bat" call "venv\Scripts\activate.bat"
if exist ".venv\Scripts\activate.bat" call ".venv\Scripts\activate.bat"
if not exist logs mkdir logs
echo [%date% %time%] engajamento >> logs\engajamento.log
python engajamento.py >> logs\engajamento.log 2>&1
