@echo off
rem Starts the watch loop on the PAPER account: it sends the tickets you confirmed and watches your stops. Close the window to stop.
rem The first time on this computer it offers the order-path check: one buy of 1 share at 1 USD on the paper account, cancelled at once.
cd /d "%~dp0.."
if not defined TRADING_RUNTIME_DIR set "TRADING_RUNTIME_DIR=%LOCALAPPDATA%\TradingSystem\runtime"
if not defined TRADING_LIMITS_FILE set "TRADING_LIMITS_FILE=%LOCALAPPDATA%\TradingSystem\limits.json"
if not defined TRADING_PAPER_CLI set "TRADING_PAPER_CLI=%LOCALAPPDATA%\MoomooCLI\bin\moomoo.exe"
rem CONFIRM_BEFORE_SEND: nothing is sent until you confirm it. Set TRADING_WATCH_MODE to ALERT_ONLY to only look.
if not defined TRADING_WATCH_MODE set "TRADING_WATCH_MODE=CONFIRM_BEFORE_SEND"
if not exist "%TRADING_PAPER_CLI%" (
  echo The official moomoo CLI was not found at "%TRADING_PAPER_CLI%". Install it and log in with quote permission only.
  pause
  exit /b 1
)
if not exist "%TRADING_LIMITS_FILE%" (
  echo There is no limits file at "%TRADING_LIMITS_FILE%". Write one first: see docs\FIRST_SESSION.md, step 0.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "import sys; from trading_system.cli_paper_exec import acceptance_dir, ACCEPTANCE_FILE; sys.exit(0 if (acceptance_dir() / ACCEPTANCE_FILE).is_file() else 1)"
if errorlevel 1 (
  echo This computer has no record of the order-path check yet, so no order can be sent.
  echo The check places ONE buy of 1 share at 1 USD on the PAPER account, which cannot fill, and cancels it.
  choice /c YN /m "Run the check now"
  if errorlevel 2 exit /b 1
  ".venv\Scripts\python.exe" -m trading_system --paper-cli "%TRADING_PAPER_CLI%" paper-accept
  if errorlevel 1 (
    echo The check did not pass. Nothing else was started. Read the answer above.
    pause
    exit /b 1
  )
)
".venv\Scripts\python.exe" -m trading_system --paper-cli "%TRADING_PAPER_CLI%" --policy "%TRADING_LIMITS_FILE%" --symbols NVDA --benchmark SPY --environment BROKER_PAPER --backend CLI_sim_trade --mode %TRADING_WATCH_MODE% watch
echo.
echo The watch loop has stopped: confirmed orders are not sent and stops are not watched.
pause
