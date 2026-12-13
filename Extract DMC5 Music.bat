@echo off
rem DHW Music Extractor launcher: works when double-clicked from any folder.
setlocal
cd /d "%~dp0"
title DHW Music Extractor
if not exist "python\python.exe" (
    echo python\python.exe is missing. Unzip the whole download, not just this file.
    echo.
    pause
    exit /b 1
)
"python\python.exe" -I "extractor\dhw_music.py" %*
set RC=%ERRORLEVEL%
if not "%RC%"=="0" (
    echo.
    echo The tool stopped with an error ^(code %RC%^).
    pause
)
endlocal & exit /b %RC%
