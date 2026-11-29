@echo off
rem Opens the local panel in your browser. Close the window to stop the panel.
cd /d "%~dp0.."
if not defined TRADING_RUNTIME_DIR set "TRADING_RUNTIME_DIR=%LOCALAPPDATA%\TradingSystem\runtime"
rem The first run creates the local ledger the panel reads.
".venv\Scripts\python.exe" -m trading_system status >nul
".venv\Scripts\python.exe" -m trading_system ui %*
echo.
echo The panel has stopped.
pause
