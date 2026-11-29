@echo off
cd /d "%~dp0"
git add historico_precos.json index.html guias.html sobre.html sitemap.xml site.css site.js posts assets >nul 2>&1
git diff --staged --quiet
if %errorlevel%==0 exit /b 0
git commit -m "Bot: atualizacao do historico, portal e artigos" >nul 2>&1
git push origin main
