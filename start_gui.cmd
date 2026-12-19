@echo off
setlocal
set "TUNEMOVES_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%TUNEMOVES_PYTHON%" (
    echo TuneMoves environment is missing. Run: python scripts/bootstrap.py --desktop
    exit /b 2
)
"%TUNEMOVES_PYTHON%" -m tunemoves gui %*
exit /b %ERRORLEVEL%
