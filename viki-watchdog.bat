@echo off
chcp 65001 >nul
title Viki OS watchdog
REM Restart Viki when /health stops answering. Use: viki-watchdog.bat install | uninstall | check | status
REM Logic lives in viki-watchdog.ps1 (per-user Task Scheduler task, no admin needed).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0viki-watchdog.ps1" %1
