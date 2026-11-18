# Verified production audit — 18 November 2026

The supported SQLite application was released and rechecked on 18 November 2026 at approximately 05:30 Pakistan time. The final application source matches the running backend and deployed frontend. This report records tested results and remaining limits; it does not claim that every historical research target or experimental feature is complete.

## Completed verification and release

| Check | Result |
| --- | --- |
| Final Linux offline backend suite | 4,242 passed, zero failures/errors; two skipped artifact/provider checks and 28 network-marked tests deselected |
| Focused backend security/configuration suite | 282 passed |
| Focused campaign and email wiring suite | 61 passed |
| Frontend tests and build | 60 passed; TypeScript and production build passed |
| Production dependency audits | Zero known backend runtime and frontend runtime vulnerabilities in the audited pins |
| Source parity | 380 backend Python modules and 109 frontend source files match the deployed release after Git newline normalization |
| Public frontend verification | All 85 build files and seven application routes verified |
| Production backup and preservation | 23 consistent SQLite backups, 910,983,168 bytes; integrity checks passed and 56 protected ledger/configuration entries stayed unchanged |
| Saved phone snapshots | 1,099 snapshots preserved and backed up |
| Live services and APIs | Main backend, phone worker, AI tunnel and nginx active; protected admin and campaign-owner reads passed |
| Account and campaign protection | Passwords, recovery configuration, sender history, delivery holds and database schemas preserved |

The release fixes legacy API authorization, signup identity validation, safe administrator bootstrap, configuration validation, runtime API-key refresh, process-liveness checking and SMS gateway lead scoring. Authenticated access to uninitialized legacy company/contact storage returns a sanitized HTTP 503; anonymous access returns HTTP 401. The modern research/CRM stores remain the supported application paths.

The persistent 3 GiB backend memory cap, verified SSH tunnel host checking and nginx hidden-file refusal are active. The original research and sending switch states were restored after verification. No business email was sent and no password, delivery hold or schema was changed by this release.

Backups, credentials, real lead databases and private verification evidence remain outside the source repository. Deployment receipts retain exact backup and source fingerprints on the host. The checked-in [source hashes](../deploy/source-hashes.json) support application parity.

## Remaining limits and earlier unfinished work

- Four high build-tool advisory entries remain from the affected picomatch dependency chain. The registry's latest picomatch 4.0.7 is still affected. A suggested Vite downgrade was tested in isolation and rejected because it reintroduced 12 direct Vite advisories. Production runtime audits are clear; the full development dependency audit is not clear.
- Campaign preparation still has 93 waiting rows and four delivery holds: the earlier audit identified eight follow-ups bound to a deleted sender and 85 rows bound to a held sender. Their sender identity and hold state were preserved. Clearing these requires valid original sender/recovery or delivery decisions.
- Earlier requested research runs have stopped, but their requested totals were not achieved. The earlier 150-target run has 119 saved results, and the later 150-target run has 23 saved results. Saved result counts are not proof of qualified, deliverable email counts.
- Twenty-four historical phone-job snapshots still show queued/running states older than the worker process. They are preserved historical snapshots, not active execution; this audit did not rerun those provider jobs.
- PostgreSQL and multi-tenant adapters remain unsupported experimental work. The production release uses SQLite and rejects unsupported storage modes.
- Offline checks do not establish external provider research or real business delivery. Existing encrypted database archives were removed from the current Git tree; earlier Git history and existing clones retain historical versions. History was not rewritten or exhaustively secret-scanned.

GitHub Actions is configured to repeat the offline backend gate and frontend tests, build and runtime dependency audit for each pushed update. Its per-commit result is available in the repository's Actions page.
