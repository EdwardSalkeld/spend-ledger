# Spend Ledger

A private, editable ledger for spending information extracted from email.

The application has a FastAPI JSON API and a React/TypeScript UI served from one process. PostgreSQL stores entries, source evidence, manual field locks and exact-merchant category rules. Alembic manages schema changes. There is no email or LLM integration in this repository.

## Running locally

Requires Python 3.14+, Node, and PostgreSQL (CI tests against PostgreSQL 18). Set these environment variables using a private environment file or secret manager:

```
LEDGER_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/spend_ledger
LEDGER_UI_USER=choose-a-user
LEDGER_UI_PASSWORD=choose-a-long-password
LEDGER_INGEST_TOKEN=choose-a-different-long-random-token
```

From `frontend/`, run `npm ci && npm run build`. From `backend/`, run `uv sync --locked`, `uv run alembic upgrade head` and `uv run uvicorn ledger.main:app --host 127.0.0.1 --port 8000`. Visit `http://127.0.0.1:8000/`. The frontend is loaded from `../frontend/dist` by default; set `LEDGER_STATIC_DIR` if running elsewhere. The server refuses to start without all three credentials. For development only, `LEDGER_DATABASE_URL=sqlite:///./dev.db` also works.

Browser authentication is HTTP Basic and ingestion uses a separate bearer token. **Use HTTPS and a private, access-controlled reverse proxy when accessing the service remotely.** Basic credentials must never travel over an unencrypted network. Configure TLS and authentication at the proxy as appropriate, and keep secrets out of the Nix store. The service checks browser mutation origins and accepts JSON only. Back up the database and verify restores.

Nix packages `.#api`, `.#frontend` and `.#migrate` are provided; `spend-ledger-migrate upgrade head` must run before starting `spend-ledger`. The packaged server binds loopback by default. `LEDGER_HOST`, `LEDGER_PORT` and `LEDGER_STATIC_DIR` can override the defaults. Deployment is intentionally not included.

## Ingestion contract

`POST /api/ingest` requires `Authorization: Bearer <LEDGER_INGEST_TOKEN>` and JSON. Example:

```json
{
  "event_id": "mail:account:message-123",
  "fields": {
    "merchant": "Example shop", "description": "Coffee",
    "amount": "12.50", "currency": "GBP", "date": "2026-11-28",
    "category": "Food", "card": "Visa 1234",
    "source_url": "https://mail.example/message/123",
    "needs_review": true
  }
}
```

Send monetary amounts as decimal strings, a three-letter uppercase currency, and ISO dates. Values may be null or omitted when unknown. Only a card label and at most four digits are accepted. Legacy queued ingestion events containing status or kind are accepted for retry compatibility, but those values are ignored.

Recognized generic masked card labels with four digits (for example, `Visa-1234`, `CARD •••• 1234`, or `Card ending 1234`) are stored as `Card ending 1234`. Labels with fewer digits or other descriptive text are preserved. The original ingested fields remain in source evidence, and the event fingerprint uses the original input so retries remain compatible. Last four digits alone do not prove two cards are the same; no entries are merged by this formatting.

`event_id` is an immutable, stable source-event identity. Repeating the identical event returns the existing entry with `replayed: true`; reusing it for different content returns 409. Include an `entry_id` only when the caller has established that the email concerns that entry; otherwise a new entry marked for review is created. The ledger does not automatically match related messages; the UI can merge duplicates explicitly, preserving evidence and redirecting old entry IDs. An unknown `entry_id` returns 404. Each source is retained as evidence; no raw email body is required. Never send full card numbers.

Browser-authenticated `GET /api/entries`, `POST /api/entries` and `PATCH /api/entries/{id}` support the UI. Edits lock individual fields so subsequent ingestion cannot overwrite them, even when the corrected value is empty. Editing a category also remembers it for future new entries from the same exact merchant name, case-insensitively, when the incoming event has no category. Changes do not rewrite older entries. The UI provides a needs-review view, search, month and category filters. Totals include all visible entries, grouped by currency.

## Tests

`cd backend && uv run pytest && uv run ruff check ledger tests migrations`. Set `LEDGER_TEST_DATABASE_URL` to a **disposable** PostgreSQL database to exercise the same tests against PostgreSQL; tests drop their tables. `cd frontend && npm ci && npm run build` checks TypeScript and builds the UI.
