@echo off
title Book Upload Helper - leave this window open
where py >nul 2>nul && (py "%~dp0Book Upload Helper.py" & goto end)
where python >nul 2>nul && (python "%~dp0Book Upload Helper.py" & goto end)
echo Python isn't installed yet. Get it free from https://www.python.org/downloads/
echo During the install, tick the box "Add Python to PATH". Then start this again.
:end
echo.
pause
