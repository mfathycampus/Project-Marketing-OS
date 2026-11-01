@echo off
rem Safe local start: never pulls, resets, or overwrites local code.
setlocal
cd /d "%~dp0"

cd backend
set "NEW_VENV=0"
if not exist ".venv\Scripts\python.exe" (
  echo [1/4] Creating virtual environment backend\.venv ...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  set "NEW_VENV=1"
)
set "PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: could not create backend\.venv. Install Python 3.11+ from python.org and run again.
  pause
  exit /b 1
)
echo     Python: %PY%

if "%NEW_VENV%"=="1" (
  echo [2/4] Installing pinned project dependencies...
  "%PY%" -m pip install --disable-pip-version-check -q -r requirements.lock
  "%PY%" -m pip install --disable-pip-version-check -q -e ".[dev]"
  if errorlevel 1 (
    echo ERROR: package install failed.
    pause
    exit /b 1
  )
  "%PY%" -m playwright install chromium
  "%PY%" -m pip install --disable-pip-version-check -q -e ".[ugc]" 2>nul
)

echo [3/4] Stopping any old server on port 8000...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr /r /c:":8000 .*LISTENING"') do taskkill /PID %%a /F >nul 2>&1

echo [4/4] Starting Marketing OS at http://localhost:8000 ...
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
