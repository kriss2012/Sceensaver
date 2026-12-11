@echo off
title Stop Live Wallpaper
echo Stopping Live Wallpaper background process...
python "%~dp0live_wallpaper.py" /stop
echo.
echo Live Wallpaper has been stopped.
echo.
pause
