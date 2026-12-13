@echo off
rem Builds Expense Tracker and its Windows installer. Double-click to run. Your data is not touched.
rem   1. the app            -> dist\Expense Tracker\Expense Tracker.exe  (PyInstaller, one folder)
rem   2. the installer      -> release\Expense-Tracker-Setup-<version>.exe  (Inno Setup 6)
rem The version number comes from app_info.py.
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install Python 3 from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during setup, then run this again.
    goto :end
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating build environment...
    python -m venv .venv || goto :fail
)
set "PY=.venv\Scripts\python.exe"

echo Installing build tools...
"%PY%" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail

echo Drawing icon...
"%PY%" make_icon.py || goto :fail

echo Writing version information...
"%PY%" tools\write_build_info.py || goto :fail
set /p VERSION=<build\version.txt

tasklist /fi "imagename eq Expense Tracker.exe" | find /i "Expense Tracker.exe" >nul
if not errorlevel 1 (
    echo.
    echo Expense Tracker is running. Close it first, then run build.bat again.
    goto :end
)

echo Building the app (takes a minute or two)...
"%PY%" -m PyInstaller --noconfirm --clean --onedir --windowed ^
    --name "Expense Tracker" --icon "%~dp0assets\icon.ico" --add-data "%~dp0assets\icon.png;assets" ^
    --version-file "%~dp0build\version_info.txt" ^
    --exclude-module tkinter --exclude-module PIL ^
    --specpath build --workpath build\work --distpath dist ^
    expense_tracker.py || goto :fail

echo Finding Inno Setup 6...
set "ISCC="
for /f "delims=" %%i in ('where ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%i"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC (
    echo.
    echo Inno Setup 6 was not found. Install it with:  winget install JRSoftware.InnoSetup
    echo or from https://jrsoftware.org/isdl.php, then run this again.
    echo The app itself was built: %~dp0dist\Expense Tracker\Expense Tracker.exe
    goto :end
)

echo Building the installer...
"%ISCC%" /Q "installer\ExpenseTracker.iss" || goto :fail

echo.
echo ============================================================
echo  Done. Installer:
echo  %~dp0release\Expense-Tracker-Setup-%VERSION%.exe
echo ============================================================
goto :end

:fail
echo.
echo Build FAILED - see the messages above.

:end
if /i not "%~1"=="nopause" pause
