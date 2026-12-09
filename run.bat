@echo off
rem FlowTurbine one-click launcher:
rem   1. pull latest code from git
rem   2. run FlowTurbine directly from source (PYTHONPATH=src),
rem      so the freshly pulled code always wins over any pip-installed copy.
rem Double-click this file every time you want to run the latest version.
cd /d %~dp0
echo === git pull ===
git checkout master || echo [warn] checkout failed - staying on current branch
git pull origin master || echo [warn] git pull failed - running local code
echo === start FlowTurbine ===
set "PYTHONPATH=%~dp0src"
python -m flowturbine
if errorlevel 1 pause
