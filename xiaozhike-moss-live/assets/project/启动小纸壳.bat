@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B -X utf8 start.py
) else (
    echo Run the xiaozhike-moss-live skill to prepare this folder first.
)
popd
pause
