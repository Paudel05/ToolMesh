@echo off
REM ToolMesh launcher for Windows. First run creates a virtual environment and installs dependencies.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if errorlevel 1 (
    echo Could not create a virtual environment. Install Python 3.10+ from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    goto setup_failed
  )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed. Check your internet connection and try again.
    goto setup_failed
  )
)
".venv\Scripts\python.exe" run_toolmesh.py %*
set "TOOLMESH_EXIT=%ERRORLEVEL%"
if not "%TOOLMESH_EXIT%"=="0" (
  echo ToolMesh exited with an error.
  pause
)
exit /b %TOOLMESH_EXIT%

:setup_failed
pause
exit /b 1
