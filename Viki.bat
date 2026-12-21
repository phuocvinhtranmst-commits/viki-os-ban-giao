@echo off
chcp 65001 >nul
title VIKI
cd /d "%~dp0"

REM ============================================================
REM  VIKI - mo nhu mot app tren Windows.
REM  Double-click: server tu chay nen (khong cua so den) roi dashboard tu mo
REM  thanh CUA SO RIENG (Edge/Chrome che do --app).
REM ============================================================

if "%JAVIS_PORT%"=="" set JAVIS_PORT=7778
set "URL=http://127.0.0.1:%JAVIS_PORT%"

REM Server dang chay roi thi KHONG khoi dong lai (start-viki.vbs se dung instance cu
REM truoc). Chi mo cua so.
curl -sf -m 2 -o nul %URL%/health 2>nul
if %errorlevel%==0 goto :open

echo Dang bat VIKI (chay nen, log o server\javis.log)...
wscript //nologo start-viki.vbs

where curl >nul 2>&1
if not %errorlevel%==0 (
  timeout /t 8 >nul
  goto :open
)
set /a _thu=0
:wait
set /a _thu+=1
if %_thu% gtr 45 goto :open
timeout /t 1 >nul
curl -sf -m 2 -o nul %URL%/health 2>nul
if not %errorlevel%==0 goto :wait

:open
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if exist "%EDGE%" ( start "" "%EDGE%" --app=%URL% & goto :eof )
set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if exist "%EDGE%" ( start "" "%EDGE%" --app=%URL% & goto :eof )
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%CHROME%" ( start "" "%CHROME%" --app=%URL% & goto :eof )
set "CHROME=%LocalAppData%\Google\Chrome\Application\chrome.exe"
if exist "%CHROME%" ( start "" "%CHROME%" --app=%URL% & goto :eof )
start "" %URL%
