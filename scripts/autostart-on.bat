@echo off
rem Starts the collector each time you sign in to Windows, in a minimised window.
rem It adds one shortcut to your own Startup folder and changes nothing else. Remove it with autostart-off.bat.
setlocal
set "TARGET=%~dp0start-collector.bat"
set "LINK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Levy Quant collector.lnk"
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK); $s.TargetPath=$env:TARGET; $s.WorkingDirectory=(Split-Path $env:TARGET); $s.WindowStyle=7; $s.Description='Levy Quant Trading System collector'; $s.Save()"
if exist "%LINK%" (echo The collector will now start when you sign in to Windows.) else (echo The shortcut could not be created.)
echo It does not start now. Double-click start-collector.bat for that.
pause
