@echo off
setlocal
set "PYTHONIOENCODING=utf-8"
"F:\python313\python.exe" -I -B -S "%~dp0pix2tex_local.py" %*
exit /b %ERRORLEVEL%
