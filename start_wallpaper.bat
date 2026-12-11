@echo off
title Start Live Wallpaper
echo Starting Live Wallpaper in the background...
start "" pythonw "%~dp0live_wallpaper.py" /start
echo.
echo Live Wallpaper is now running in the background and has been added to your Windows Startup folder.
echo.
pause
