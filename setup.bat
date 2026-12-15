@echo off
rem FlowTurbine dev environment setup (run once, or after cloning):
rem   1. pull latest code from git
rem   2. install the package in editable mode with dev extras (pytest, ruff)
rem   3. run the full test suite as a sanity check
rem After this, develop with any editor; use run.bat to launch the app.
cd /d %~dp0
echo === git pull ===
git checkout master || echo [warn] checkout failed - staying on current branch
git pull origin master || echo [warn] git pull failed
echo === install dev environment (editable + pytest + ruff) ===
python -m pip install -e ".[dev]"
if errorlevel 1 (
    echo [error] pip install failed - check python/pip in PATH
    pause
    exit /b 1
)
echo === sanity check: run test suite ===
set "PYTHONPATH=%~dp0src"
python -m pytest tests -q
if errorlevel 1 pause
echo === setup done - edit code, then launch with run.bat ===
pause
