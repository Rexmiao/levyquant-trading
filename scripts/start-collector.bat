@echo off
rem Reads the other markets every five minutes, raises alerts, and listens to your Telegram bot. Close the window to stop.
cd /d "%~dp0.."
if not defined TRADING_RUNTIME_DIR set "TRADING_RUNTIME_DIR=%LOCALAPPDATA%\TradingSystem\runtime"
rem The official moomoo CLI, for overnight prices (market data only). Without it the collector simply reads no overnight prices.
if not defined TRADING_PAPER_CLI if exist "%LOCALAPPDATA%\MoomooCLI\bin\moomoo.exe" set "TRADING_PAPER_CLI=%LOCALAPPDATA%\MoomooCLI\bin\moomoo.exe"
".venv\Scripts\python.exe" -m trading_system ext-snapshot --every 300
echo.
echo The collector has stopped.
pause
