@echo off
rem Explicit safe update: fast-forward only; never stash, reset, or discard local work.
setlocal
cd /d "%~dp0"
set "BRANCH=claude/charming-brown-rrrbc9"

where git >nul 2>&1 || (echo ERROR: git is not installed. & goto :end)
git diff --quiet && git diff --cached --quiet
if errorlevel 1 (
  echo ERROR: local changes exist. Commit or save them before updating.
  goto :end
)

echo Fetching updates from origin/%BRANCH% ...
git fetch origin %BRANCH% || (echo ERROR: could not reach GitHub. & goto :end)
git merge --ff-only origin/%BRANCH%
if errorlevel 1 (
  echo ERROR: update is not a fast-forward. No files were changed.
  echo Resolve the branch divergence manually, then run this script again.
  goto :end
)
if exist "backend\.venv\Scripts\python.exe" (
  echo Installing pinned dependencies...
  "backend\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r backend\requirements.lock
  "backend\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -e "backend[dev]"
  if errorlevel 1 (
    echo ERROR: dependency installation failed after update.
    goto :end
  )
)
for /f "delims=" %%c in ('git log -1 --format^="%%h %%s"') do echo Now at: %%c
echo Update complete.

:end
if /i not "%~1"=="nopause" pause
