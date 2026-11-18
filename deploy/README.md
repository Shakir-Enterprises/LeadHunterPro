# Production deployment

The supported deployment runs the main SQLite FastAPI application, an independent phone worker and the built React app behind HTTPS nginx. Use Python 3.12 and one main Uvicorn worker. Node.js is needed on the build machine, not for serving the generated frontend.

## Prepare a new host

1. Copy `backend/app`, `backend/requirements`, `backend/migrations`, `backend/alembic.ini` and any required maintenance scripts to `/opt/leadhunter/backend`. Keep the existing host's private `company_profile.json` during upgrades. On a fresh host, create `/opt/leadhunter/backend/company_profile.json` from the sanitized `backend/company_profile.example.json` and configure your own seller identity before outreach. Do not upload local databases, `output`, keys or private evidence.
2. Create `/opt/leadhunter/venv` with Python 3.12 and install the audited Linux `backend/requirements/requirements.lock.txt` pins from the uploaded tree. The portable `requirements.txt` is available for Windows development.
3. Copy `deploy/env.production` to `/opt/leadhunter/.env` and replace placeholders on the host. Generate a random authentication secret. On a fresh host, set a unique strong `LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD` before first start; this setting does not change an existing administrator's password. Keep `LEADHUNTER_STORE_BACKEND=sqlite` and `LEADHUNTER_MULTI_TENANT_ENABLED=false`.
4. Build the frontend with `npm ci`, `npm test` and `npm run build`. Deploy only the generated `frontend/dist` to `/var/www/leadhunter`.
5. Install the main and phone systemd templates. Use the optional tunnel template only after separately provisioning its SSH key and verifying the AI server fingerprint through a trusted channel.
6. Install the nginx template, replace its public hostname and provision TLS with Certbot. Run `nginx -t` before reloading.

```bash
python3 -m venv /opt/leadhunter/venv
/opt/leadhunter/venv/bin/pip install -r /opt/leadhunter/backend/requirements/requirements.lock.txt
sudo systemctl daemon-reload
sudo systemctl enable --now leadhunter leadhunter-phone-facts
sudo nginx -t
sudo systemctl reload nginx
curl --fail http://127.0.0.1:8000/api/v1/health
```

The runtime databases are created in the configured application directories. A new host has no sender credentials, research history or recovery mailbox. Provision recovery transport separately before offering password reset; never use a username-only reset or a fixed default password as recovery instructions.

## Updates and rollback

Build and verify an isolated candidate first. Record source and asset hashes, current service state, job activity, holds and database snapshots. Apply only the reviewed files. A backend restart must wait for active research/preparation or use a separately reviewed maintenance/resume procedure.

Keep previous source and assets for rollback. Preserve old hashed assets while clients may still reference them. Verify public asset hashes, authenticated API reads and database ledgers after release. A runtime-only memory override disappears at reboot, so install the persistent `MemoryMax=3G` setting.

Keep secrets and the actual seller profile in protected host files, with backups outside the source repository. A private GitHub repository is still unsuitable for production credentials or lead databases. Use [the post-deployment checklist](verification-checklist.md) to record the verified result.
