@echo off
:: Navega ate a pasta do bot
cd /d "C:\Users\ferag\OneDrive\Documents\bot-amazon-promocoes"

:: Ativa o ambiente virtual correto (.venv)
call .venv\Scripts\activate.bat

:: Forca o Python a ler e escrever emojis corretamente no Windows
set PYTHONIOENCODING=utf-8

echo ========== >> execucao_log.txt
echo Iniciando coleta em: %date% as %time% >> execucao_log.txt
echo ========== >> execucao_log.txt

:: Limpa index.lock orfao se nenhum git.exe estiver rodando
tasklist /FI "IMAGENAME eq git.exe" 2>NUL | find /I /N "git.exe">NUL
if "%ERRORLEVEL%"=="1" (
    if exist ".git\index.lock" del /f /q ".git\index.lock"
)

git pull --rebase --autostash >> execucao_log.txt 2>&1

:: Roda o bot (coleta em lote + Telegram + fila do X) e registra tudo no log
.venv\Scripts\python.exe bot.py >> execucao_log.txt 2>&1

:: Atualiza o GitHub Pages
git add historico_precos.json *.html site.css site.js sitemap.xml assets/ >> execucao_log.txt 2>&1
git add posts/ >> execucao_log.txt 2>&1
git diff --staged --quiet
if errorlevel 1 (
  git commit -m "Atualizacao automatica: Novos precos, graficos e artigos" >> execucao_log.txt 2>&1
  git push >> execucao_log.txt 2>&1
)

echo Finalizado em: %date% as %time% >> execucao_log.txt
echo. >> execucao_log.txt
exit /b 0