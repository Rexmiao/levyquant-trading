# Deployment Boundary for the Standalone Repository and the HF Display

**English** · [简体中文](DEPLOYMENT.zh-CN.md)

Current status (2026-11-28): the source code is public under the MIT license in the GitHub repository `levyquant-trading` (the full license text is in `LICENSE` at the repository root). The Hugging Face Space is still only a plan. It has not been created, and no paid hardware has been enabled. The order engine runs only on the user's own computer. The public repository and any future display page cannot change the acceptance status of any account.

Historical note (2026-11-27): at that time, only a standalone local project was delivered. The GitHub repository and the HF Space had not been created, and nothing had been pushed or published. Paper authentication and the real paper loop had not yet been accepted at that time. For the later acceptance results, see [VALIDATION.md](VALIDATION.md).

## GitHub

This project uses a separate public repository, `levyquant-trading`. It is kept apart from the repository of Alpha Trading Lab, another research project by the author. It does not reuse or modify the remote of that project. Pushes do not force-overwrite existing history.

What is public:

- Source code, tests, specifications and documentation, dependency declarations, `LICENSE`, and sanitized examples.
- The provenance record `docs/REFERENCE_BASELINE.json` (the sources and hashes of the reference files).

What is not public:

- `.venv`, runtime directories, databases and ledgers, and order logs.
- Raw market data and unsanitized reports.
- The limits file (the file used by `--policy`) and real configuration.
- Credentials and account information.
- The original text of the frozen reference specifications (kept only on the author's computer; the repository holds only the provenance record above).

The sources and hashes of the reference files are kept in this project's documentation. Running the tests does not need a checkout of the reference project.

Every user must run `paper-accept` once, on their own computer, against their own paper account. The command writes the local acceptance record (on Windows, `%LOCALAPPDATA%\TradingSystem\paper-acceptance.json`) only when all checks pass and the test order is confirmed as cancelled. Without this record, the order channel stays closed. This record is not published with the repository, so a freshly cloned repository is closed by default.

## Hugging Face Space

The Space is currently only a plan. The order engine never runs on the Space.

The first version is recommended to be Private. It shows only sanitized strategy signals, risk readiness status, and aggregated paper execution status. It is independent of the Alpha Trading Lab research Space. The name, visibility, read method and data retention period will be decided before the actual deployment.

The local backend actively produces a sanitized read-only snapshot with a fixed structure. The Space does not load the `trading_system` execution package, VeighNa, the moomoo SDK, broker private keys or authentication configuration. It does not mount the active SQLite database. It does not call broker interfaces. It does not accept order placement, cancellation, confirmation or mode switching from the web page. Visitors, page refreshes and HF process restarts cannot affect execution.

Only approved fields are published: strategy version, bar / observation time, public signals, risk reason codes, and the necessary aggregated quantities. Real account identifiers, broker order IDs, raw order / fill / asset responses, cash amounts, raw market data files, and any client_id that can be linked to an identity do not enter the default snapshot. If a per-trade paper display is needed later, the sanitized IDs, the scope and the retention policy must be defined first, and accepted separately.

If HF needs to read a private published artifact, only a separate, minimal, read-only credential is configured. It cannot read or obtain broker credentials. A publishing failure is shown clearly as unavailable / stale, and does not fall back to teaching data. Teaching displays are always labelled separately.

## Acceptance Before Deployment

1. The standalone local project can be installed, and can run the offline tests and doctor, without the Alpha Trading Lab paths and environment. The reference project files are unchanged.
2. The authentication blocker or the real acceptance result has been recorded. The page shows the current status truthfully (it shows NOT_CONFIGURED when not configured), and does not label a fake broker or SHADOW as real paper fills.
3. Check the list of files to upload for sensitive files, fields and sources. Runtime data does not enter Git commits or the image build context.
4. Confirm that the push target is `levyquant-trading`, and that the authorization used for the push covers only this one repository. Confirm the separate HF name and Private visibility.
5. After deploying within the free tier, verify read-only behaviour, the stale status, data isolation and log sanitization in a new session. Do not install execution tasks, and do not run a second copy of the local executor.
