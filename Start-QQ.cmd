@echo off
setlocal
cd /d "%~dp0" || exit /b 1
uv run --locked --no-sync python -X utf8 -m tools.qq_memory start
set "QQ_EXIT=%ERRORLEVEL%"
if not "%QQ_EXIT%"=="0" pause
exit /b %QQ_EXIT%
