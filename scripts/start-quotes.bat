@echo off
rem Records the quotes of the watched symbols every five seconds into a local file. Market data only. Close the window to stop.
rem Watched: SPY, QQQ, every symbol with a price alert, the shares the system holds, the strategy's symbols. Add more after the file name: start-quotes.bat MU,AMD
cd /d "%~dp0.."
if not defined TRADING_RUNTIME_DIR set "TRADING_RUNTIME_DIR=%LOCALAPPDATA%\TradingSystem\runtime"
if not defined TRADING_PAPER_CLI set "TRADING_PAPER_CLI=%LOCALAPPDATA%\MoomooCLI\bin\moomoo.exe"
if "%~1"=="" (
  ".venv\Scripts\python.exe" -m trading_system quote-record --every 5
) else (
  ".venv\Scripts\python.exe" -m trading_system quote-record --every 5 --add %1
)
echo.
echo The quote recorder has stopped.
pause
