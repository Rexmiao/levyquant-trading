@echo off
rem Opens the local panel in your browser. Close the window to stop the panel.
cd /d "%~dp0.."
if not defined TRADING_RUNTIME_DIR set "TRADING_RUNTIME_DIR=%LOCALAPPDATA%\TradingSystem\runtime"
rem Your limits file, if you have written one. Without it the panel shows everything but takes no tickets.
if not defined TRADING_LIMITS_FILE set "TRADING_LIMITS_FILE=%LOCALAPPDATA%\TradingSystem\limits.json"
rem The first run creates the local ledger the panel reads.
".venv\Scripts\python.exe" -m trading_system status >nul
if exist "%TRADING_LIMITS_FILE%" (
  ".venv\Scripts\python.exe" -m trading_system --policy "%TRADING_LIMITS_FILE%" ui %*
) else (
  ".venv\Scripts\python.exe" -m trading_system ui %*
)
echo.
echo The panel has stopped.
pause
