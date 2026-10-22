@echo off
REM ===========================================================================
REM Footprint redesign tool — start everything (Windows). Double-click, or run start.bat in a terminal.
REM Same steps as start.sh. Needs Anaconda/Miniconda (conda on the PATH, or run from "Anaconda Prompt").
REM NOTE: written for Windows but not yet tested on a Windows machine.
REM ===========================================================================
cd /d "%~dp0"
call conda activate footprint 2>nul || (
  echo Creating the conda environment 'footprint' ^(Python 3.12^) - first time only...
  call conda create -y -q -n footprint python=3.12 || goto :error
  call conda activate footprint || goto :error
)
for /f "tokens=5" %%p in ('netstat -ano ^| findstr :8000 ^| findstr LISTENING') do taskkill /PID %%p /F >nul 2>&1
git pull --ff-only || echo WARNING: could not update - continuing with the current version
python -m pip install -q -r requirements.txt || goto :error
if not exist data\consolidated\consolidated.xlsx (
  echo No data yet: generating the fictional demo data and running the pipeline...
  python -m demo_data_generator.messy || goto :error
  python -m demo_data_generator.client_answers || goto :error
  python -m backend.ingestion.run || goto :error
  python -m backend.quality.run || goto :error
  python -m backend.model.run || goto :error
)
echo Dashboard - keep this window open, Ctrl+C to stop
python -m backend.api.run
goto :eof
:error
echo Something went wrong - see the message above.
pause
