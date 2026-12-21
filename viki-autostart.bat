@echo off
chcp 65001 >nul
title Tu khoi dong Viki OS
REM Tu khoi dong Viki cung Windows. Dung: viki-autostart.bat install | uninstall | status
REM Logic nam trong viki-autostart.ps1 (ghi/xoa muc JavisOS trong HKCU Run, khong can quyen
REM admin). Bat roi thi dang nhap may la server tu chay nen va tu mo dashboard (0.306.0).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0viki-autostart.ps1" %1
