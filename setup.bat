@echo off
REM One-time setup. Run by double-clicking or from a VS Code terminal.
cd /d "%~dp0backend"
python -m venv .venv
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cd validator
call npm install
cd ..\..
echo.
echo Setup finished. Now run run_all.bat
pause
