# Final audit scope

The release is based on the running main-server SQLite backend captured on 17 November 2026, and the sealed frontend source whose fresh build exactly matches the previously deployed 85-file frontend release.

The audit checks service health, database integrity, protected API reads, historical sender identity, account validation, legacy API authorization, keyboard access, production dependency advisories, build output and release hashes. Offline test runs use temporary databases and block external connections. Real business sends, provider downloads, actual production password changes and delivery-hold removal are outside this verification.

PostgreSQL/tenant work remains local and unsupported. Historical auth/template, discovery evidence and clock fixtures are reconciled against the supported SQLite contracts while preserving their business assertions. The final report records the complete offline gate separately from focused checks. Network-marked integration tests, actual provider research and consequential production mutations are not covered by an offline pass.

The final tree excludes real lead records, credentials, private release evidence and encrypted database archives. Removing an archive from this release tree does not erase its prior Git history.

Current receipts and the final result belong in the final audit report; do not reuse the 13 November counters as fresh observations.
