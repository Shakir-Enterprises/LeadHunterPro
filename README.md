# LeadHunter Pro

LeadHunter Pro is a browser application for company research, lead qualification, phone intelligence, saved contacts and personalized outreach. This repository contains the supported SQLite production application, its React frontend, tests and deployment templates.

The live site is https://leadhuntarpro.online. The final source export starts from the running backend and the exact source that reproduces its deployed frontend. Secrets, lead databases, mailboxes and operational backups are kept outside the repository.

## Stack

- Python 3.12, FastAPI and a single Uvicorn worker.
- SQLite stores for research, campaigns, accounts and operational state.
- React 18, React Router, TypeScript and Vite.
- nginx and systemd on Ubuntu; a separate phone worker and an optional verified SSH tunnel to Ollama.

PostgreSQL and tenant adapters are experimental and are not an enabled production mode. The release refuses unsupported storage modes rather than starting a partially functioning deployment.

## Local development

Use Python 3.12 and Node.js 24 LTS. Native TypeScript tests require Node.js 22.18 or newer.

The portable dependency file below supports Windows development. Linux production deployments use the audited `backend/requirements/requirements.lock.txt` pins.

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements/requirements.txt
cp deploy/env.development.example backend/.env
# Configure AUTH_SECRET_KEY and a unique strong LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD before first start.
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

In a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

The development server forwards `/api` requests to the backend. Configure the AI and search providers through the protected admin UI or environment variables. A fresh installation has no research data, connected sender accounts or provider credentials. Before outreach, configure your seller identity in a private `backend/company_profile.json`, starting from `backend/company_profile.example.json`. Preserve the existing private profile during upgrades. Bootstrap settings preserve an existing administrator's password.

## Verification

```bash
cd frontend
npm test
npm run build
npm audit --omit=dev

cd ../backend
python scripts/verify_offline.py --report ../work/verification/report.json
```

The offline runner copies application sources and tests into a disposable directory, isolates SQLite databases and blocks external connections. Network-marked integration tests are excluded. The command above saves its report, log and JUnit XML under the ignored `work/verification/` directory. GitHub Actions runs this gate and the frontend tests/build for each update. Live crawls and business sends require separately configured providers and sender accounts.

## Deployment and operations

Read [the deployment runbook](deploy/README.md), [the final audit result](docs/final-audit-report.md), and [the audit scope](docs/final-audit-scope.md). Keep one main Uvicorn worker, HTTPS, authentication and the protected account recovery flow enabled. Back up the SQLite stores consistently and keep the backup and encryption material off GitHub.

Sender holds and missing historical senders are deliberate delivery safeguards. A deleted sender identity must never be replaced by a different account merely to clear a queue.

No open-source license has been selected for this project.
