@echo off
REM Build locale SRE.exe sul Vapex (alternativa a GitHub Actions).
REM Richiede Python gia installato. Una tantum scarica PyInstaller+pywebview.
setlocal
cd /d "%~dp0"
py -m pip install --upgrade -r requirements-build.txt || goto :errore
py -m PyInstaller --clean --noconfirm SRE.spec || goto :errore
echo.
echo Fatto: dist\SRE\SRE.exe (onedir, con cartella _internal)
echo Doppio clic su dist\SRE\SRE.exe: finestra propria, niente browser, niente finestra nera.
pause
exit /b 0
:errore
echo Build non riuscita: manda a Sara uno screenshot di questa finestra.
pause
exit /b 1
