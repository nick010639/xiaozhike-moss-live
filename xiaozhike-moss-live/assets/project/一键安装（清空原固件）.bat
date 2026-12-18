@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Run the xiaozhike-moss-live skill to prepare this folder first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 start.py --install
if errorlevel 1 pause
popd
