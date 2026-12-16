@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

echo ==================================================
echo   HittaJulen - Lokal AI-bildsokning
echo ==================================================
echo.

REM 1. Use local .venv if it already exists
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
    goto :run
)

REM 2. Find an installed Python 3 interpreter
set "SYS_PY="
where py >nul 2>&1 && (
    py -3.12 -c "import sys" >nul 2>&1 && set "SYS_PY=py -3.12"
    if not defined SYS_PY (
        py -3 -c "import sys" >nul 2>&1 && set "SYS_PY=py -3"
    )
)
if not defined SYS_PY (
    where python >nul 2>&1 && set "SYS_PY=python"
)

if not defined SYS_PY (
    echo [FEL] Python 3 hittades inte pa denna dator.
    echo Ladda ner Python 3.12 fran https://www.python.org/downloads/
    echo (Kryssa i "Add python.exe to PATH" vid installationen.)
    pause
    exit /b 1
)

REM 3. If system Python already has all dependencies installed, use it directly
%SYS_PY% -c "import torch, transformers, fastapi, uvicorn, PIL, numpy, sentencepiece" >nul 2>&1
if %errorlevel%==0 (
    set "PY_CMD=%SYS_PY%"
    goto :run
)

REM 4. Otherwise create an isolated .venv and install dependencies automatically
echo Forsta gangen HittaJulen startas installeras nodvandiga Python-paket i .venv...
%SYS_PY% -m venv .venv
if errorlevel 1 (
    echo [FEL] Kunde inte skapa virtuell miljo (.venv).
    pause
    exit /b 1
)

set "PY_CMD=.venv\Scripts\python.exe"
"%PY_CMD%" -m pip install --upgrade pip

REM Auto-detect NVIDIA GPU for CUDA-accelerated PyTorch
where nvidia-smi >nul 2>&1
if %errorlevel%==0 (
    echo NVIDIA-grafikkort hittades - installerar PyTorch med CUDA-stod...
    "%PY_CMD%" -m pip install torch --index-url https://download.pytorch.org/whl/cu128
) else (
    echo Inget NVIDIA-grafikkort hittades - installerar PyTorch for CPU...
    "%PY_CMD%" -m pip install torch
)

"%PY_CMD%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [FEL] Installationen av paket misslyckades.
    pause
    exit /b 1
)

:run
echo.
echo Startar HittaJulen pa http://127.0.0.1:8765 ...
echo (Stang inte detta fonster medan du anvander appen.)
echo.
start "" "http://127.0.0.1:8765"
%PY_CMD% server.py
pause
