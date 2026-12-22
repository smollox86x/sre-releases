@echo off
setlocal
cd /d "%~dp0"
title S.R.E. - Sara Radiance Entity

where py >nul 2>nul
if %errorlevel%==0 (
  py sara_agente.py
  goto fine
)

where python >nul 2>nul
if %errorlevel%==0 (
  python sara_agente.py
  goto fine
)

echo Python non trovato.
echo Installa Python da python.org, poi riprova.
pause
exit /b 1

:fine
echo.
echo S.R.E. si e fermata. Puoi chiudere questa finestra.
pause
