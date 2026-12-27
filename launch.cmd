@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%CD%\src;%PYTHONPATH%"

where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 (
        py -3.12 -m bottleneck_sim.launcher
        set "launcher_exit=%ERRORLEVEL%"
        goto finished
    )
)

where python >nul 2>&1
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 (
        python -m bottleneck_sim.launcher
        set "launcher_exit=%ERRORLEVEL%"
        goto finished
    )
)

echo Python 3.12 or newer was not found.
echo Install Python from https://www.python.org/downloads/ and try again.
pause
exit /b 2

:finished
if not "%launcher_exit%"=="0" (
    echo.
    echo The launcher exited with code %launcher_exit%.
    pause
)
exit /b %launcher_exit%
