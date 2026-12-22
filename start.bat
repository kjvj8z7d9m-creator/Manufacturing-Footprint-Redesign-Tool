@echo off
REM ===========================================================================
REM Footprint redesign tool - start everything (Windows). Double-click, or run in a terminal:
REM   start.bat                 install, (re)build demo data if missing, open the dashboard
REM   start.bat --update        also fetch the latest version of the code first (git pull, fast-forward only)
REM   start.bat --port 8001     use another port
REM Python environment: conda env "footprint" if conda is available, else a local .venv (Python 3.11+ needed).
REM Nothing is ever killed: if the port is busy, the script stops and says so.
REM Data folder: <repo>\data by default. Another folder (e.g. OneDrive shared with the team):
REM   setx FOOTPRINT_DATA_DIR "%USERPROFILE%\OneDrive - Firm\Client X\footprint-data"  (new terminal after setx)
REM   or data_dir: in config\project.yaml. Demo data is only generated in an EMPTY data folder.
REM NOTE: not yet tested on a Windows machine.
REM ===========================================================================
setlocal
cd /d "%~dp0"
set PORT=8000
set UPDATE=0
:args
if "%~1"=="" goto :env
if "%~1"=="--update" (set UPDATE=1& shift & goto :args)
if "%~1"=="--port" (set PORT=%~2& shift & shift & goto :args)
echo Unknown option: %~1
goto :error

:env
echo.
echo [1/6] Python environment
where conda >nul 2>&1
if %errorlevel%==0 (
  call conda activate footprint 2>nul || (
    echo Creating the conda environment 'footprint' ^(Python 3.12^) - first time only...
    call conda create -y -q -n footprint python=3.12 || goto :error
    call conda activate footprint || goto :error
  )
) else (
  if not exist .venv\Scripts\activate.bat (
    echo conda not found: creating a local virtual environment in .venv - first time only...
    python -m venv .venv || goto :error
  )
  call .venv\Scripts\activate.bat || goto :error
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" || (echo Python 3.11 or newer is needed. & goto :error)

echo [2/6] Checking that port %PORT% is free
netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul
if %errorlevel%==0 (
  echo Port %PORT% is already in use ^(a dashboard may still be running in another window^).
  echo Stop it with Ctrl+C in that window, or run:  start.bat --port 8001
  goto :error
)

if "%UPDATE%"=="1" (
  echo [3/6] Fetching the latest version
  git pull --ff-only || echo WARNING: could not update - continuing with the current version
) else (
  echo [3/6] Code update skipped ^(use --update to fetch the latest version^)
)

echo [4/6] Packages
python -m pip install -q -r requirements.txt || goto :error

python -m backend.paths
for /f "delims=" %%s in ('python -m backend.paths --state') do set DATA_STATE=%%s
if "%DATA_STATE%"=="empty" (
  echo [5/6] No data yet: generating the fictional demo data and running the pipeline...
  python -m demo_data_generator.messy || goto :error
  python -m demo_data_generator.client_answers || goto :error
  python -m demo_data_generator.benchmarks --if-missing || goto :error
  python -m backend.ingestion.run || goto :error
  python -m backend.quality.run || goto :error
  python -m backend.model.run || goto :error
) else if "%DATA_STATE%"=="client_files" (
  echo [5/6] Client files found but no consolidated data: running the data pipeline ^(no demo data^)
  python -m backend.ingestion.run || echo WARNING: the pipeline stopped - fix it from the dashboard
  python -m backend.quality.run
  python -m backend.model.run
) else (
  echo [5/6] Data found
)

echo [6/6] Dashboard - keep this window open, Ctrl+C to stop
python -m backend.api.run --port %PORT%
goto :eof

:error
echo Something went wrong - see the message above.
pause
exit /b 1
