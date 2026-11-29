@echo off
rem Stops starting the collector when you sign in to Windows. A collector that is running now keeps running.
set "LINK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Levy Quant collector.lnk"
if exist "%LINK%" (del "%LINK%" & echo Removed. The collector no longer starts with Windows.) else (echo It was not set to start with Windows.)
pause
