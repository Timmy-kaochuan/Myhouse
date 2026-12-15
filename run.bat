@echo off
rem FlowTurbine one-click launcher:
rem   1. pull latest code from git
rem   2. install missing dependencies automatically
rem   3. run FlowTurbine directly from source (PYTHONPATH=src),
rem      so the freshly pulled code always wins over any pip-installed copy.
rem Double-click this file every time you want to run the latest version.
cd /d %~dp0
echo === git pull ===
git checkout master || echo [warn] checkout failed - staying on current branch
git pull origin master || echo [warn] git pull failed - running local code
echo === check dependencies ===
python -c "import PySide6, numpy, scipy, matplotlib, fluids, CoolProp" >nul 2>&1
if errorlevel 1 (
    echo [info] installing dependencies - one-time setup...
    python -m pip install -e .
    if errorlevel 1 (
        echo [error] dependency install failed - check python/pip in PATH
        pause
        exit /b 1
    )
)
echo === start FlowTurbine ===
set "PYTHONPATH=%~dp0src"
python -m flowturbine
if errorlevel 1 pause
