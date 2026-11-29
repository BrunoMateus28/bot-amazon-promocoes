@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "venv\Scripts\activate.bat" call "venv\Scripts\activate.bat"
if exist ".venv\Scripts\activate.bat" call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chrome
if not exist assets\broll mkdir assets\broll
if not exist assets\musica mkdir assets\musica
if not exist logs mkdir logs
if not exist saida mkdir saida
where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo.
  echo FFmpeg NAO encontrado. Instale com:  winget install Gyan.FFmpeg
  echo Depois feche e abra o terminal.
)
echo.
echo Proximos passos:
echo  1. Copie .env.template para .env e preencha (inclua as variaveis novas).
echo  2. Rode login_x.bat e login_tiktok.bat (login manual uma unica vez).
echo  3. Rode agendar_tarefas.bat.
echo  4. Opcional: coloque clipes seus em assets\broll e musicas livres em assets\musica.
pause
