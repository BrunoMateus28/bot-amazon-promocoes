@echo off
chcp 65001 >nul
cd /d "%~dp0"
set P=%~dp0
echo Criando tarefas no Agendador do Windows...

schtasks /Delete /F /TN "Bardo Coleta" >nul 2>&1
schtasks /Delete /F /TN "Bardo Render" >nul 2>&1
schtasks /Delete /F /TN "Bardo Poster" >nul 2>&1
schtasks /Delete /F /TN "Bardo Engajamento Manha" >nul 2>&1
schtasks /Delete /F /TN "Bardo Engajamento Tarde" >nul 2>&1

REM Coleta: a cada 2 horas, dentro do dia
schtasks /Create /F /SC HOURLY /MO 2 /ST 07:00 /TN "Bardo Coleta" /TR "wscript.exe \"%P%rodar_invisivel.vbs\" automacao_bardo.bat"

REM Render de videos: 4 vezes ao dia (so gera ate a meta diaria)
schtasks /Create /F /SC DAILY /ST 11:30 /TN "Bardo Render" /TR "wscript.exe \"%P%rodar_invisivel.vbs\" render.bat"
schtasks /Create /F /SC DAILY /ST 15:30 /TN "Bardo Render 2" /TR "wscript.exe \"%P%rodar_invisivel.vbs\" render.bat"
schtasks /Create /F /SC DAILY /ST 18:30 /TN "Bardo Render 3" /TR "wscript.exe \"%P%rodar_invisivel.vbs\" render.bat"

REM Poster: a cada 10 minutos (so abre o navegador se houver algo na fila)
schtasks /Create /F /SC MINUTE /MO 10 /TN "Bardo Poster" /TR "wscript.exe \"%P%rodar_invisivel.vbs\" poster.bat"

REM Posts de comunidade do X
schtasks /Create /F /SC DAILY /ST 09:15 /TN "Bardo Engajamento Manha" /TR "wscript.exe \"%P%rodar_invisivel.vbs\" engajamento.bat"
schtasks /Create /F /SC DAILY /ST 16:10 /TN "Bardo Engajamento Tarde" /TR "wscript.exe \"%P%rodar_invisivel.vbs\" engajamento.bat"

echo.
echo Pronto. Se existir uma tarefa antiga que chama o automacao_bardo.bat, apague-a no Agendador.
pause
