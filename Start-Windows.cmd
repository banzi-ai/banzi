@echo off
setlocal
cd /d "%~dp0"
py.exe -3 -B -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if errorlevel 1 goto usepython
py -3 -B -X utf8 launch.py setup %*
goto result
:usepython
python.exe -B -X utf8 launch.py setup %*
:result
if errorlevel 1 pause
endlocal
