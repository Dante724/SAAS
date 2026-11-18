# Archived: Gmail inbox reading

**Removed:** 2026-11-16, on the owner's decision (send-only Gmail for now).

**Why:** `gmail.readonly` is a Google *restricted* scope. Using it in production needs Google's restricted-scope verification plus a yearly CASA security assessment by an outside lab: about $540–3,000+ a year and 1–3 weeks per assessment. Send-only (`gmail.send`) needs only the normal Google verification, with no CASA. See `reports/Beta hosting with Google and QuickBooks.md`.

**What was removed:**
- `https://www.googleapis.com/auth/gmail.readonly`, dropped from `GMAIL_SCOPE` in `backend/services/email_oauth.py`
- `email_oauth.list_recent()`, which read the last 2 days of the shop's inbox
- `GMAIL_LIST`, the Gmail list-messages URL that `list_recent()` called
- `POST /api/integrations/email/poll`, which pulled inbox messages into Chats as email threads. Nothing in the web app called it.

## How to restore

The full code is at git tag `archive/gmail-inbox-read`.

1. Bring back the old code:

   ```bash
   git show archive/gmail-inbox-read:backend/services/email_oauth.py
   ```

   ```bash
   git show archive/gmail-inbox-read:backend/routers/integrations_email.py
   ```

   ```bash
   git show archive/gmail-inbox-read:backend/tests/test_gmail_send_ingest.py
   ```

2. Before turning it on in production:
   - Complete Google restricted-scope verification and CASA.
   - Shops already connected must reconnect Gmail to grant the read scope.
