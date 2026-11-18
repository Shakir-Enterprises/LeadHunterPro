# Production file manifest

| Repository source | Host path |
|---|---|
| `backend/app/` | `/opt/leadhunter/backend/app/` |
| `backend/requirements/requirements.lock.txt` | `/opt/leadhunter/backend/requirements/requirements.lock.txt` for audited Linux installation |
| `backend/requirements/requirements.txt` | portable Windows development dependency specification |
| `backend/company_profile.example.json` | starting template for a privately configured `/opt/leadhunter/backend/company_profile.json` on a fresh host |
| `backend/migrations/`, `backend/alembic.ini` | `/opt/leadhunter/backend/` preserving their relative paths |
| verified `frontend/dist/` build | `/var/www/leadhunter/` |
| `deploy/env.production` template | `/opt/leadhunter/.env` after replacing placeholders privately |
| `deploy/systemd/*.service` | `/etc/systemd/system/` |
| `deploy/nginx/leadhunter.conf` | `/etc/nginx/sites-available/leadhunter` |

Preserve the existing host's actual `company_profile.json` during upgrades. Configure your own seller identity before outreach on a fresh host; keep the actual profile outside Git. The tunnel `.service.example` requires separate host/key provisioning and verified host identity. See [the deployment runbook](README.md).

Do not upload local `output`, databases, keys, mailboxes, node_modules, temporary directories, environment files or Git history into the web root. Production data and recovery transport require separate provisioning. Tests and maintenance scripts are source artifacts, not public web assets.
