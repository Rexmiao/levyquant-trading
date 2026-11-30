@echo off
rem Puts one shortcut named "Levy Quant" on your desktop. It opens start-all.bat. Delete the shortcut to undo; nothing else is changed.
setlocal
set "TARGET=%~dp0start-all.bat"
powershell -NoProfile -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Levy Quant.lnk')); $s.TargetPath=$env:TARGET; $s.WorkingDirectory=(Split-Path $env:TARGET); $s.Description='Levy Quant Trading System: start everything'; $s.Save(); if (Test-Path (Join-Path $d 'Levy Quant.lnk')) { 'The shortcut is on your desktop.' } else { 'The shortcut could not be created.' }"
echo It starts nothing now. Double-click the shortcut for that.
pause
