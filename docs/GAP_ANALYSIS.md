# Implementation and Gap Audit

**English** · [简体中文](GAP_ANALYSIS.zh-CN.md)

This table was written on 2026-11-27 and is the audit record of that time. Changes after 2026-11-28 are noted inside each row and are summarised in the "2026-11-28 Update" section after the table.

Alpha Trading Lab is another, separate research project by the author. This project only reads its commit `06136b1f3c09ed7adceb70744b9777a37a55ac38` as a reference. It does not import its code, and it does not use the historical run results of that project as acceptance for this project. The source and the per-file hashes are in [REFERENCE_BASELINE.json](REFERENCE_BASELINE.json).

| Check item | Reference implementation / problem found | Handling in the independent project |
| --- | --- | --- |
| Independence | The execution module depends on the five-minute validation inside the research package; it reuses the ALPHA configuration and the default market-data key path. | The execution module and the pure in-memory validation are extracted and pinned; local `trading_system.replay`, a separate `.venv` and `TRADING_*` configuration, with no fallback to reading the credentials of other projects. |
| Paper authentication | The factory may enter READY based on `authorization_confirmed`, while there is no server-side paper-only proof. | The REST backend gets a hard gate in source code (`SERVER_PAPER_ONLY_SCOPE_VERIFIED=False`), which refuses before configuration, keys and network; the REST backend is currently still `NOT_CONFIGURED`, and no configuration item can bypass this. The official authorization contract of REST and its actual permissions are still to be verified. From 2026-11-28, order placement goes through the official command-line backend instead, and the gate is a local acceptance record; see the update after the table. |
| Read-only account discovery | Discovery is coupled inside the execution factory and depends on the market-data provider; the read-only core does not include today's orders, and it reuses the client name of the reference project. | New `auth_contract`: a read-only entry point with two gates, an evidence checklist plus the factory gate, which does not depend on market data or the ledger; the read-only core adds a GET for today's orders and keeps the time-in-force field; the client name is changed to this project. The callback, token storage and login CLI are still not implemented. |
| Signal protocol | The internal portfolio payload lacks versioned per-stock messages that can be exchanged independently. | Adds immutable messages, a deterministic decision_id, freshness, and data / model fingerprints; the runner saves them and validates them again before execution. |
| Risk control | Checks for cash, equity, position ownership, limit price, RTH, UNKNOWN and quotes already exist. | Kept, with protocol validation added; for a new order the quote must be strictly less than 5 seconds old and the signal within 120 seconds (changed from 60 seconds to 120 seconds on 2026-11-28). At most one share, one order per capture, 1000 US dollars, and manual positions are not taken over; from 2026-11-28 a `--policy` limits file can set other caps, and when that file is not provided the caps are still one share and 1000 US dollars. |
| Order cancellation | The adapter already has a cancel method; the runner and the CLI have no explicit operation entry point. | Adds `cancel client_id`, which checks the persistent identity and the economic content and routes through the same MainEngine; it shares the adapter lock. ACK, final state and fills are handled separately. |
| REST DAY | The order placement endpoint has no `time_in_force` parameter, and the time-in-force field in query results is not kept. | The write gate is closed by default; the returned time in force is kept. Unknown or GTC does not delete fills, and it persistently blocks new orders; the actual DAY default still waits for broker evidence. |
| Fills and recovery | Cumulative quantity / amount deltas, UNKNOWN, and OMS projection after SQLite already exist. | The ledger is kept; fixes the case where RECONCILED was reported although the reconciliation still needed revision. Adds demos for cancellation, restart and duplicate fills. |
| VeighNa logging | Importing the engine can create file log handles first, which affects cleanup of Windows temporary directories. | The framework file log and console log are turned off before the engine is imported; the audit is still saved by the runner. |
| Model / rebalancing | The first strategy is only a momentum rule on six historical bars; a positive weight maps to 0 / 1 share. | It is not called a DL prediction or full weight rebalancing; the full daily M1, model deployment, persistent SHADOW, and the overnight exit policy are still not complete. |
| Remote | The original research repository and the research Space do not belong to the independent execution project. | On 2026-11-27 only a new local Git repository was created. The source code is now public under the MIT license in the separate GitHub repository `levyquant-trading`; the Private HF Space is still a later plan. |

## 2026-11-28 Update

- Order placement channel: the order placement path of the official command-line backend is now wired into the command line (`cli.py` builds the adapter through `build_cli_paper_adapter`) and the gateway.
- Order placement gate: it is no longer a source-code constant but a local acceptance record. The command `paper-accept` writes this record after all checks pass and after it confirms that the test order has been cancelled; on Windows it is `%LOCALAPPDATA%\TradingSystem\paper-acceptance.json`. A freshly cloned repository is closed by default, and every user must run `paper-accept` once against their own paper account.
- The author's machine: `paper-accept` passed once on 2026-11-28 (15 checks), when the acceptance record mechanism did not exist yet; it has not been re-run since the change to a record file.
- Policy limits (the `--policy` file), order tickets, and synthetic stops / trailing stops (`trading_system/desk.py`) are implemented and wired into the runtime; so far they have only been verified offline.
- Current offline tests: 1484 passed.
- Release: the source code, tests and documents are public; the original text of the frozen reference specifications is not published with the repository, and the source record [REFERENCE_BASELINE.json](REFERENCE_BASELINE.json) is published with the repository.

The order of preconditions for real acceptance is: the official zero-live authorization contract and the actual grant → US paper identity → read-only account reconciliation → fresh market data and the DAY/RTH / exit policy → a one-share paper order, the final state of its cancellation, and cumulative fills → restart / disconnect recovery. Code tests cannot remove the preconditions.

Reproducible checks:

```powershell
& '.\.venv\Scripts\python.exe' -m trading_system doctor
& '.\.venv\Scripts\python.exe' -m trading_system.demo
& '.\.venv\Scripts\python.exe' -m pytest -q
python scripts/verify_reference.py '<absolute path of Alpha Trading Lab>'
```

The last command needs a separate checkout of Alpha Trading Lab on the local machine; it only reads and compares hashes, and it can be skipped when that project is not present, without affecting the offline tests.

The results of each round are in [VALIDATION.md](VALIDATION.md). Credentials, accounts, the active SQLite and full broker responses must not be put into the documents above.
