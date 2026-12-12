@echo off
REM DeskPilot - one double-click sets up the OS agent, then opens it.
REM It does all of this by itself: Python 3.12, the app environment,
REM the windows-use package, pyautogui for fast typing, Ollama,
REM and the qwen2.5 model.
REM The vision model downloads only when you use Vision mode.
REM Nothing is manual. If a step fails it says so in plain words
REM and stops. It never pretends the setup worked.
REM Run this file every time. Later runs are fast: finished steps are skipped.
setlocal EnableDelayedExpansion
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set ANONYMIZED_TELEMETRY=false
cd /d "%~dp0"
echo.
echo ===== DeskPilot setup =====
echo.
call :find_python
if errorlevel 1 goto :failed
call :make_venv
if errorlevel 1 goto :failed
call :check_vcredist
call :check_packages
if errorlevel 1 goto :failed
call :check_ollama
if errorlevel 1 goto :failed
call :check_models
if errorlevel 1 goto :failed
echo.
echo ===== Setup complete. Opening DeskPilot... =====
echo Type a task in the window and press Run. The agent clicks and types on your screen.
echo The Stop button stops it at any time.
echo Tick Vision in the window for apps the text list cannot see. It is slower and downloads the vision model once.
.venv\Scripts\python.exe -c "import PySide6" >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python.exe -u app.py
) else (
  .venv\Scripts\python.exe -u app_qt.py
)
if errorlevel 1 (
  echo DeskPilot stopped with an error. See the lines above for the details.
  pause
  exit /b 1
)
echo.
echo DeskPilot closed. Press any key to close this window.
pause >nul
exit /b 0

:failed
echo.
echo Setup stopped. Fix the message above, then double-click this file again.
pause
exit /b 1

REM ---------- Python 3.12 ----------
:find_python
set PYCMD=
py -3.12 --version >nul 2>&1
if not errorlevel 1 set PYCMD=py -3.12
if "%PYCMD%"=="" (
  where python >nul 2>&1
  if not errorlevel 1 (
    for /f "tokens=2" %%v in ('python --version 2^>^&1') do set PYVER=%%v
    echo !PYVER! | findstr /b "3.13" >nul
    if errorlevel 1 set PYCMD=python
  )
)
if "%PYCMD%"=="" (
  echo Python is not installed. Installing Python 3.12 now, please wait...
  winget install Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  py -3.12 --version >nul 2>&1
  if not errorlevel 1 set PYCMD=py -3.12
)
if "%PYCMD%"=="" (
  echo Could not find or install Python 3.12.
  echo Install it from python.org and tick Add python.exe to PATH,
  echo then double-click this file again.
  exit /b 1
)
echo Found Python:
%PYCMD% --version
exit /b 0

REM ---------- Virtual environment ----------
:make_venv
if not exist .venv\Scripts\python.exe (
  echo Creating the app environment with Python 3.12...
  %PYCMD% -m venv .venv
  if errorlevel 1 (
    echo Could not create the virtual environment.
    exit /b 1
  )
)
exit /b 0

REM ---------- Windows C++ libraries ----------
REM Best-effort: if this step fails, setup still goes on.
:check_vcredist
echo Checking the Windows C++ libraries the agent packages need...
winget install Microsoft.VCRedist.2015+.x64 --accept-source-agreements --accept-package-agreements >nul 2>&1
exit /b 0

REM ---------- Package, VERIFIED ----------
REM The setup is only done when the package actually imports.
REM If it fails to import, the check names it and shows the exact error.
:check_packages
set NEED_INSTALL=1
if exist .installed (
  call :check_imports
  if not errorlevel 1 set NEED_INSTALL=0
)
if "%NEED_INSTALL%"=="1" (
  echo Installing windows-use. First run takes a few minutes, please wait...
  call :ensure_pip
  if errorlevel 1 (
    echo Could not repair pip in the app environment.
    echo Delete the .venv folder in this folder, then double-click
    echo this file again to rebuild it.
    exit /b 1
  )
  !PIPCMD! --upgrade pip
  !PIPCMD! windows-use pyautogui groq google-genai
  if errorlevel 1 (
    echo windows-use failed to install. Check your internet,
    echo then double-click this file again to retry.
    exit /b 1
  )
  call :check_imports
  if errorlevel 1 (
    echo The import check failed. The failing package and its error
    echo are shown above. Send those lines to Lupus.
    exit /b 1
  )
  echo ok > .installed
)
echo Package ready.
if not exist .installed-voice (
  .venv\Scripts\python.exe -c "import faster_whisper" >nul 2>&1
  if errorlevel 1 (
    echo Installing voice packages for talking and listening...
    call :ensure_pip
    !PIPCMD! faster-whisper sounddevice edge-tts pyttsx3
  )
  .venv\Scripts\python.exe -c "import faster_whisper" >nul 2>&1
  if not errorlevel 1 echo ok > .installed-voice
)
if not exist .installed-ui (
  .venv\Scripts\python.exe -c "import customtkinter, PIL" >nul 2>&1
  if errorlevel 1 (
    echo Installing the modern interface package...
    call :ensure_pip
    !PIPCMD! customtkinter pillow
  )
  .venv\Scripts\python.exe -c "import customtkinter, PIL" >nul 2>&1
  if not errorlevel 1 echo ok > .installed-ui
)
if not exist .installed-qt (
  .venv\Scripts\python.exe -c "import PySide6" >nul 2>&1
  if errorlevel 1 (
    echo Installing the premium animated interface. One time, big download...
    call :ensure_pip
    !PIPCMD! PySide6-Essentials
  )
  .venv\Scripts\python.exe -c "import PySide6" >nul 2>&1
  if not errorlevel 1 echo ok > .installed-qt
)
exit /b 0

REM ---------- pip inside the app environment ----------
REM Some Python installs create the environment without pip.
REM Repair it, or install through the system pip aimed at the
REM environment. Sets PIPCMD to the working install command.
:ensure_pip
set PIPCMD=.venv\Scripts\python.exe -m pip install
.venv\Scripts\python.exe -m pip --version >nul 2>&1
if not errorlevel 1 exit /b 0
echo The app environment is missing pip. Repairing it...
.venv\Scripts\python.exe -m ensurepip --upgrade >nul 2>&1
.venv\Scripts\python.exe -m pip --version >nul 2>&1
if not errorlevel 1 exit /b 0
%PYCMD% -m pip --version >nul 2>&1
if errorlevel 1 %PYCMD% -m ensurepip --upgrade >nul 2>&1
%PYCMD% -m pip --version >nul 2>&1
if errorlevel 1 exit /b 1
set PIPCMD=%PYCMD% -m pip install --python .venv\Scripts\python.exe
exit /b 0

REM ---------- Import check, one package at a time ----------
:check_imports
for %%M in (windows_use pyautogui groq google.genai) do (
  .venv\Scripts\python.exe -c "import %%M" >nul 2>&1
  if errorlevel 1 (
    echo The package %%M did not import. Here is the exact error:
    .venv\Scripts\python.exe -c "import %%M"
    exit /b 1
  )
)
exit /b 0

REM ---------- Ollama ----------
:check_ollama
where ollama >nul 2>&1
if errorlevel 1 (
  if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\Ollama;%PATH%"
  )
)
where ollama >nul 2>&1
if errorlevel 1 (
  echo Ollama is not installed. Installing it now, please wait...
  winget install Ollama.Ollama --accept-source-agreements --accept-package-agreements
  if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\Ollama;%PATH%"
  )
)
where ollama >nul 2>&1
if errorlevel 1 (
  echo Could not find or install Ollama.
  echo Install it from ollama.com/download, then double-click this file again.
  exit /b 1
)
curl -s -m 5 http://127.0.0.1:11434/api/tags >nul 2>&1
if errorlevel 1 (
  echo Starting Ollama in the background...
  start "" /min ollama serve
  call :wait_for_ollama
  if errorlevel 1 (
    echo Ollama did not start. Open the Ollama app once,
    echo then double-click this file again.
    exit /b 1
  )
)
echo Ollama is running.
exit /b 0

:wait_for_ollama
set WAITED=0
:wait_loop
curl -s -m 3 http://127.0.0.1:11434/api/tags >nul 2>&1
if not errorlevel 1 exit /b 0
timeout /t 3 /nobreak >nul
set /a WAITED+=3
if %WAITED% LSS 30 goto :wait_loop
exit /b 1

REM ---------- AI model ----------
:check_models
ollama list 2>nul | findstr /i /L /C:"qwen2.5:3b" >nul
if errorlevel 1 (
  echo Downloading the chat model qwen2.5. One time only, please wait...
  ollama pull qwen2.5:3b
  if errorlevel 1 (
    echo Could not download qwen2.5. Check your internet,
    echo then double-click this file again.
    exit /b 1
  )
)
echo AI model ready.
exit /b 0
