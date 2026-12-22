@echo off
rem DHW Music Extractor launcher: works when double-clicked from any folder.
setlocal
cd /d "%~dp0"
title DHW Music Extractor
rem the window stays open at the end unless --yes / --no-pause was given; only this file pauses (see DHW_BAT)
set "DHW_BAT=1"
set "PAUSE_AT_END=1"
rem not "for %%A in (%*)": a folder name with a bracket in it would end that list and stop this file
:next_arg
if "%~1"=="" goto args_done
if /i "%~1"=="--yes" set "PAUSE_AT_END="
if /i "%~1"=="-y" set "PAUSE_AT_END="
if /i "%~1"=="--no-pause" set "PAUSE_AT_END="
shift /1
goto next_arg
:args_done
if not exist "python\python.exe" (
    echo python\python.exe is missing. Unzip the whole download, not just this file.
    echo.
    if defined PAUSE_AT_END pause
    exit /b 1
)
"python\python.exe" -I "extractor\dhw_music.py" %*
set RC=%ERRORLEVEL%
if defined PAUSE_AT_END (
    echo.
    if not "%RC%"=="0" echo The tool stopped with an error ^(code %RC%^).
    pause
)
endlocal & exit /b %RC%
