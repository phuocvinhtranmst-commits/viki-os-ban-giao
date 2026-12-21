@echo off
chcp 65001 >nul
title Dung Viki OS
echo Dang tim va tat Viki OS...
REM Logic giet nam trong stop-viki.ps1 (giet theo dung python cua venv + chu port 7777).
REM KHONG dung timeout o day: chay an qua VBS se loi "Input redirection is not supported".
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-viki.ps1"
REM Don cua so CMD den "Viki OS" kieu cu con sot (flow moi chay an, khong tao cua so nay).
taskkill /F /FI "IMAGENAME eq cmd.exe" /FI "WINDOWTITLE eq Viki OS*" >nul 2>&1
echo Xong.
exit /b 0
