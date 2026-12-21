@echo off
chcp 65001 >nul
title VIKI OS
cd /d "%~dp0"

if "%JAVIS_PORT%"=="" set JAVIS_PORT=7778
echo Bat VIKI OS chay NEN - khong con cua so den (port %JAVIS_PORT%)...
REM Viec tat instance cu + chay server AN giao het cho start-viki.vbs (cua so an hoan toan).
REM Log ghi vao server\javis.log (mo file do neu can xem loi). Tat server: stop-viki.bat.
wscript //nologo start-viki.vbs

echo.
echo Da bat. Cho ~10 giay roi mo http://localhost:%JAVIS_PORT% va bam Ctrl+Shift+R.
echo (Tat server: chay stop-viki.bat. Xem loi: mo file server\javis.log)
timeout /t 4 >nul
