@echo off
py -3.13 -B "%~dp0battle_assets\battle_assets.py" %*
exit /b %errorlevel%
