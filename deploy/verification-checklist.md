# Post-deployment verification

Use this checklist after following [the deployment runbook](README.md). Record the check time, release source and asset hashes, service state and results. Use current observations; previous release counters are historical.

## Service and local API health

```bash
sudo systemctl status leadhunter leadhunter-phone-facts --no-pager
curl --fail http://127.0.0.1:8000/api/v1/health
sudo journalctl -u leadhunter -n 50 --no-pager
sudo nginx -t
```

Both required services should be active, the health endpoint should return HTTP 200, and the current startup should have no restart loop or new traceback. If the verified Ollama tunnel is part of the deployment, check its service separately. Log output can contain private operational details; keep it outside the repository.

## HTTPS, frontend and anonymous access

Replace `YOUR_DOMAIN` with the deployed hostname. Curl must validate the TLS certificate.

```bash
curl --fail https://YOUR_DOMAIN/ -o /tmp/leadhunter-index.html
curl -s -o /dev/null -w '%{http_code}\n' https://YOUR_DOMAIN/api/v1/leads/jobs
curl -s -o /dev/null -w '%{http_code}\n' https://YOUR_DOMAIN/api/v1/jobs
curl -s -o /dev/null -w '%{http_code}\n' https://YOUR_DOMAIN/.env
```

The homepage should serve the release's HTML. Both anonymous job-list requests should return 401, and the dotfile request should return 404. Verify every referenced frontend asset against the build manifest and confirm the main SPA routes load. Keep old hashed assets available while existing clients may still reference them.

## Authenticated read-only checks

Open the HTTPS site and sign in with the administrator's configured credentials. A fresh host requires its unique bootstrap password before first start. Existing administrator passwords are preserved; there is no fixed default password.

Check the owned research history, saved companies, contacts, phone views, campaign details, activity and account settings using existing records. Check desktop and mobile layout and the browser console. Confirm unauthorized accounts cannot read another user's records. Do not put session cookies, tokens or real record exports in Git or screenshots intended for publication.

Compare protected database ledgers, existing job results and delivery holds with the pre-release snapshot. Sender history must retain its recorded identity: an unavailable historical sender must not become a different current account. A successful read does not verify a new research run or an actual business send.

## Recovery and consequential operations

Provision and verify dedicated recovery transport before offering password reset. Recovery requires an expiring, single-use emailed proof; a username alone cannot authorize a password change. Verify the form and invalid-link refusal without changing a production password.

New research, connected-provider calls, reset-email delivery, production password changes, business sends and changes to delivery holds require their own authorized test scope. They are not routine post-deployment checks. Never install or download an AI model as part of this checklist.

If a check fails, preserve the evidence, identify the specific cause and use the reviewed rollback procedure when needed. Report which checks passed and which remain unverified.
