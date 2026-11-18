# Gmail OAuth setup

The current application requests `openid`, `email`, `profile`, `gmail.send`, `gmail.readonly` and `gmail.modify`. These identify the connected account, send messages, support reply detection and inbox reading, and allow inbox actions such as marking read/unread, starring and trashing. Earlier send-only connections may need reconnection to grant the additional permissions. Gmail passwords are not used in this OAuth flow; stored tokens are encrypted at rest.

## Configure the Google project

1. Create or select the operator's Google Cloud project and enable the Gmail API.
2. Configure the OAuth consent screen with the application's actual identity, support address, privacy policy and terms. Declare the scopes requested by `app/email_accounts/google.py`; the consent description must cover the enabled inbox and sending features.
3. For a project in Testing mode, add the intended users as test users. Check Google's current audience, user-limit and token-expiration requirements. Verification and production publishing are separate operator decisions; this repository does not establish their current approval status or assessment cost.
4. Create an OAuth client of type Web application. Set its authorized redirect URI to the exact value formed from `PUBLIC_BASE_URL` plus `/api/v1/email-accounts/google/callback`. For the current production domain, that is `https://leadhuntarpro.online/api/v1/email-accounts/google/callback`.

See [Google's Gmail scope reference](https://developers.google.com/workspace/gmail/api/auth/scopes) and current Google Cloud verification guidance before offering the integration publicly. Some requested scopes are restricted and may require additional verification or assessment.

## Configure the host privately

The production systemd services load `/opt/leadhunter/.env`. Set these values there, using the credentials for the selected Google project and the actual HTTPS origin:

```text
GOOGLE_CLIENT_ID=REPLACE_WITH_CLIENT_ID.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=REPLACE_WITH_CLIENT_SECRET
PUBLIC_BASE_URL=https://YOUR_DOMAIN
EMAIL_TOKEN_KEY=REPLACE_WITH_GENERATED_FERNET_KEY
```

For local development, the application reads `backend/.env`. Keep credential values and token files outside Git and public web directories.

Generate a Fernet key with the installed runtime:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep `EMAIL_TOKEN_KEY` stable once accounts are connected. When it is unset, token encryption derives its key from `AUTH_SECRET_KEY`; rotating that authentication secret would then make stored tokens unreadable. Changing an existing encryption key requires a separate credential-migration plan.

Apply environment changes through the reviewed maintenance procedure after confirming research and preparation are idle. A main-service restart can interrupt active work.

## Connect and verify

Sign in on the HTTPS site, then use Settings → Email accounts → Connect Gmail and review Google's requested permissions. Confirm the connected account's identity and granted capabilities using protected read-only account details. Keep tokens, mailbox data and private record exports outside release evidence intended for publication.

A connection check does not prove a business send or inbox modification. Sending a test email, changing a message, disconnecting an existing sender or completing a public-verification demonstration requires its own authorized scope. Preserve delivery holds and the recorded identities of historical senders.
