@echo off
rem One double-click for the everyday windows: the collector, the watch loop on the PAPER account, the quote recorder and the panel.
rem Whatever is already running is left alone; the rest is started, each in its own window. Close a window to stop that part.
rem The watch loop sends only what you confirmed. Nothing here records or confirms an order.
cd /d "%~dp0.."
if not defined TRADING_RUNTIME_DIR set "TRADING_RUNTIME_DIR=%LOCALAPPDATA%\TradingSystem\runtime"
rem The first run creates the local ledger.
".venv\Scripts\python.exe" -m trading_system status >nul
".venv\Scripts\python.exe" -m trading_system start-all
echo.
echo This window can be closed. The parts keep running in their own windows.
timeout /t 15
