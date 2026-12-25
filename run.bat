@echo off
rem Desktop Playground launcher: double-click, or run "run.bat --mute" etc. (any python -m desktop options work).
rem Needs Python 3.11+ with PySide6, comtypes, numpy and pywin32, and your local Webbed extraction (see README).
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
    echo Python was not found. Install Python 3.11+ from https://www.python.org/ and tick "Add to PATH".
    pause
    exit /b 1
)

%PY% -c "import PySide6, numpy, comtypes" >nul 2>nul
if errorlevel 1 (
    echo Installing the required packages...
    %PY% -m pip install PySide6 comtypes numpy pywin32 || (pause & exit /b 1)
)

echo Starting Desktop Playground. Ctrl+Alt+C control mode, Ctrl+Alt+Q quit.
%PY% -m desktop %*
if errorlevel 3 if not errorlevel 4 (
    pause
    exit /b 0
)
if errorlevel 1 (
    echo.
    echo Desktop Playground stopped with an error. The log is in %USERPROFILE%\DesktopPlaygroundLocal\logs\desktop.log
    pause
)
endlocal
