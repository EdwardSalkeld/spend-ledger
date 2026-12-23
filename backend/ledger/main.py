import base64
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import create_engine, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .cards import normalize_card
from .db import CategoryRule, Entry, EntryAlias, EntryChange, Evidence
from .schemas import Change, Fields, Ingest, LegacyFields, Merge, Patch

DATABASE_URL = os.environ.get(
    "LEDGER_DATABASE_URL", "postgresql+psycopg://localhost/spend_ledger"
)
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
UI_USER = os.environ.get("LEDGER_UI_USER", "")
UI_PASSWORD = os.environ.get("LEDGER_UI_PASSWORD", "")
INGEST_TOKEN = os.environ.get("LEDGER_INGEST_TOKEN", "")
AGENT_TOKEN = os.environ.get("LEDGER_AGENT_TOKEN", "")
STATIC_DIR = Path(os.environ.get("LEDGER_STATIC_DIR", "../frontend/dist"))


@asynccontextmanager
async def lifespan(_app):
    if not UI_USER or not UI_PASSWORD or not INGEST_TOKEN:
        raise RuntimeError(
            "LEDGER_UI_USER, LEDGER_UI_PASSWORD and LEDGER_INGEST_TOKEN are required"
        )
    if AGENT_TOKEN and AGENT_TOKEN == INGEST_TOKEN:
        raise RuntimeError("LEDGER_AGENT_TOKEN must differ from LEDGER_INGEST_TOKEN")
    yield


app = FastAPI(title="Spend Ledger", lifespan=lifespan)


@app.middleware("http")
async def auth(request: Request, call_next):
    header = request.headers.get("authorization", "")
    ok = False
    request.state.actor = "owner"
    if request.url.path == "/api/ingest":
        ok = bool(INGEST_TOKEN) and hmac.compare_digest(
            header.encode(), ("Bearer " + INGEST_TOKEN).encode()
        )
    elif header.startswith("Bearer "):
        path = request.url.path
        ok = (
            bool(AGENT_TOKEN)
            and hmac.compare_digest(header.encode(), ("Bearer " + AGENT_TOKEN).encode())
            and (path == "/api/entries" or path.startswith("/api/entries/"))
        )
        if ok and path == "/api/entries" and request.method not in ("GET", "HEAD"):
            return JSONResponse(
                {"detail": "The agent token cannot create entries"}, status_code=403
            )
        request.state.actor = "agent"
    elif header.startswith("Basic ") and UI_USER and UI_PASSWORD:
        try:
            decoded = base64.b64decode(header[6:], validate=True).decode()
            user, password = decoded.split(":", 1)
            ok = hmac.compare_digest(
                user.encode(), UI_USER.encode()
            ) and hmac.compare_digest(password.encode(), UI_PASSWORD.encode())
        except ValueError, UnicodeDecodeError:
            pass
    if not ok:
        return JSONResponse(
            {"detail": "Authentication required"},
            status_code=401,
            headers={"WWW-Authenticate": "Basic realm=spend-ledger"}
            if request.url.path != "/api/ingest"
            else {},
        )
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and request.url.path != "/api/ingest"
    ):
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin and urlsplit(origin).netloc != request.headers.get("host")
        ):
            return JSONResponse(
                {"detail": "Cross-origin request denied"}, status_code=403
            )
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            return JSONResponse({"detail": "JSON required"}, status_code=415)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


def session():
    with Session(engine) as db:
        yield db


DBSession = Annotated[Session, Depends(session)]


def output(entry: Entry, db: Session):
    data = Fields.model_validate(entry).model_dump(mode="json")
    data.update(
        id=entry.id,
        version=entry.version,
        voided_at=entry.voided_at.isoformat() if entry.voided_at else None,
        locked_fields=[
            field for field in entry.locked_fields if field not in {"status", "kind"}
        ],
        created_at=entry.created_at.isoformat(),
        updated_at=entry.updated_at.isoformat(),
    )
    data["evidence"] = [
        {
            "event_id": e.id,
            "source_url": e.source_url,
            "received_at": e.received_at.isoformat(),
        }
        for e in db.scalars(
            select(Evidence)
            .where(Evidence.entry_id == entry.id)
            .order_by(Evidence.received_at)
        )
    ]
    return data


def snapshot(entry: Entry, db: Session):
    """Everything needed to see, or restore by hand, an entry before a change."""
    data = {
        column.name: getattr(entry, column.name) for column in Entry.__table__.columns
    }
    data["evidence"] = db.scalars(
        select(Evidence.id).where(Evidence.entry_id == entry.id).order_by(Evidence.id)
    ).all()
    data["aliases"] = db.scalars(
        select(EntryAlias.old_id)
        .where(EntryAlias.entry_id == entry.id)
        .order_by(EntryAlias.old_id)
    ).all()
    return jsonable_encoder(data, custom_encoder={Decimal: str})


def resolve(entry_id: int, db: Session):
    """Follow a merged entry's old id to the entry that kept its evidence."""
    alias = db.get(EntryAlias, entry_id)
    return db.get(Entry, alias.entry_id if alias else entry_id)


def lock(ids: list[int], db: Session):
    # A consistent order stops overlapping merges from deadlocking.
    entries = db.scalars(
        select(Entry).where(Entry.id.in_(ids)).order_by(Entry.id).with_for_update()
    ).all()
    return {entry.id: entry for entry in entries}


def found(entry_id: int, entries: dict[int, Entry], db: Session):
    if entry_id in entries:
        return entries[entry_id]
    if alias := db.get(EntryAlias, entry_id):
        raise HTTPException(
            409, f"Entry {entry_id} was merged into entry {alias.entry_id}"
        )
    raise HTTPException(404, "Entry not found")


def check_version(entry: Entry, expected: int | None):
    if expected is not None and entry.version != expected:
        raise HTTPException(
            409, f"Entry {entry.id} changed: expected {expected}, now {entry.version}"
        )


def check_active(entry: Entry):
    if entry.voided_at:
        raise HTTPException(409, f"Entry {entry.id} is voided; restore it first")


class Operation:
    """One audited change. Create it only after locking the affected entries, so
    that a concurrent retry sees the first attempt's committed record."""

    def __init__(self, request, db, action, entry_id, body: Change):
        self.db, self.action, self.entry_id, self.body = db, action, entry_id, body
        self.actor = request.state.actor
        if self.actor == "agent":
            required = ["operation_id", "reason", "expected_version"]
            if action == "merge":
                required.append("expected_source_version")
            if missing := [key for key in required if getattr(body, key) is None]:
                raise HTTPException(422, "Agent changes require " + ", ".join(missing))
        self.fingerprint = hashlib.sha256(
            json.dumps(
                [action, entry_id, body.model_dump(mode="json", exclude_unset=True)],
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    def replayed(self):
        """Return the current entry when this exact operation already happened."""
        if self.body.operation_id is None:
            return None
        previous = self.db.scalar(
            select(EntryChange).where(
                EntryChange.operation_id == self.body.operation_id
            )
        )
        if previous is None:
            return None
        if previous.fingerprint != self.fingerprint:
            raise HTTPException(409, "Operation identity already used differently")
        return output(resolve(self.entry_id, self.db), self.db)

    def record(self, *entries: Entry, source_id: int | None = None):
        """Save the entries as they are now. Call before modifying them."""
        self.db.add(
            EntryChange(
                operation_id=self.body.operation_id,
                fingerprint=self.fingerprint,
                action=self.action,
                actor=self.actor,
                reason=self.body.reason,
                entry_id=self.entry_id,
                source_id=source_id,
                before=[snapshot(entry, self.db) for entry in entries],
            )
        )

    def commit(self, entry: Entry):
        entry.version += 1
        entry.updated_at = datetime.now(UTC)
        try:
            self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            raise HTTPException(409, "Conflicting change; reload and retry") from error
        self.db.refresh(entry)
        return output(entry, self.db)


@app.get("/api/entries")
def list_entries(db: DBSession, include_voided: bool = False):
    query = select(Entry).order_by(Entry.date.desc().nulls_last(), Entry.id.desc())
    if not include_voided:
        query = query.where(Entry.voided_at.is_(None))
    return [output(entry, db) for entry in db.scalars(query).all()]


@app.get("/api/entries/{entry_id}")
def get_entry(entry_id: int, db: DBSession):
    entry = resolve(entry_id, db)
    if entry is None:
        raise HTTPException(404, "Entry not found")
    return output(entry, db)


@app.get("/api/entries/{entry_id}/changes")
def list_changes(entry_id: int, db: DBSession):
    changes = db.scalars(
        select(EntryChange)
        .where(or_(EntryChange.entry_id == entry_id, EntryChange.source_id == entry_id))
        .order_by(EntryChange.id)
    )
    return [
        {
            "operation_id": change.operation_id,
            "action": change.action,
            "actor": change.actor,
            "reason": change.reason,
            "entry_id": change.entry_id,
            "source_id": change.source_id,
            "before": change.before,
            "created_at": change.created_at.isoformat(),
        }
        for change in changes
    ]


@app.post("/api/entries", status_code=201)
def create_entry(fields: Fields, db: DBSession):
    entry = Entry(**fields.model_dump(), locked_fields=list(fields.model_fields_set))
    entry.card = normalize_card(entry.card)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return output(entry, db)


@app.patch("/api/entries/{entry_id}")
def edit_entry(entry_id: int, patch: Patch, request: Request, db: DBSession):
    entries = lock([entry_id], db)
    operation = Operation(request, db, "edit", entry_id, patch)
    if (replay := operation.replayed()) is not None:
        return replay
    entry = found(entry_id, entries, db)
    check_version(entry, patch.expected_version)
    check_active(entry)
    values = Fields.model_validate(entry).model_dump()
    changes = patch.model_dump(exclude_unset=True, exclude=set(Change.model_fields))
    try:
        validated = Fields(**{**values, **changes})
    except ValidationError as error:
        raise HTTPException(422, detail=json.loads(error.json())) from error
    operation.record(entry)
    for key in changes:
        setattr(entry, key, getattr(validated, key))
    if "card" in changes:
        entry.card = normalize_card(entry.card)
    # Only the owner's choice of category becomes a rule for future entries.
    if "category" in changes and entry.merchant and operation.actor == "owner":
        merchant = entry.merchant.strip().casefold()
        if merchant:
            rule = db.get(CategoryRule, merchant)
            if entry.category:
                if rule:
                    rule.category = entry.category
                else:
                    db.add(CategoryRule(merchant=merchant, category=entry.category))
            elif rule:
                db.delete(rule)
    entry.locked_fields = sorted(set(entry.locked_fields) | set(changes))
    return operation.commit(entry)


@app.post("/api/entries/{entry_id}/void")
def void_entry(entry_id: int, change: Change, request: Request, db: DBSession):
    return set_voided("void", entry_id, change, request, db)


@app.post("/api/entries/{entry_id}/restore")
def restore_entry(entry_id: int, change: Change, request: Request, db: DBSession):
    return set_voided("restore", entry_id, change, request, db)


def set_voided(
    action: str, entry_id: int, change: Change, request: Request, db: Session
):
    entries = lock([entry_id], db)
    operation = Operation(request, db, action, entry_id, change)
    if (replay := operation.replayed()) is not None:
        return replay
    entry = found(entry_id, entries, db)
    check_version(entry, change.expected_version)
    if bool(entry.voided_at) == (action == "void"):
        return output(entry, db)
    operation.record(entry)
    entry.voided_at = datetime.now(UTC) if action == "void" else None
    return operation.commit(entry)


@app.post("/api/entries/{entry_id}/merge")
def merge_entry(entry_id: int, merge: Merge, request: Request, db: DBSession):
    if entry_id == merge.source_id:
        raise HTTPException(422, "Choose a different source entry")
    entries = lock([entry_id, merge.source_id], db)
    operation = Operation(request, db, "merge", entry_id, merge)
    if (replay := operation.replayed()) is not None:
        return replay
    target = found(entry_id, entries, db)
    alias = db.get(EntryAlias, merge.source_id)
    if alias and alias.entry_id == target.id:
        return output(target, db)
    source = found(merge.source_id, entries, db)
    check_version(target, merge.expected_version)
    check_version(source, merge.expected_source_version)
    check_active(target)
    check_active(source)
    operation.record(target, source, source_id=source.id)
    for field in (
        "merchant",
        "description",
        "amount",
        "currency",
        "date",
        "category",
        "card",
        "source_url",
    ):
        if getattr(target, field) is None and field not in target.locked_fields:
            setattr(target, field, getattr(source, field))
            # A manual correction stays protected when it moves to the target.
            if field in source.locked_fields:
                target.locked_fields = sorted({*target.locked_fields, field})
    db.execute(
        update(Evidence)
        .where(Evidence.entry_id == source.id)
        .values(entry_id=target.id)
    )
    db.execute(
        update(EntryAlias)
        .where(EntryAlias.entry_id == source.id)
        .values(entry_id=target.id)
    )
    db.add(EntryAlias(old_id=source.id, entry_id=target.id))
    db.flush()
    db.delete(source)
    return operation.commit(target)


@app.post("/api/ingest")
async def ingest(event: Ingest, request: Request, db: DBSession):
    raw = await request.json()
    try:
        legacy_fields = LegacyFields.model_validate(raw["fields"])
    except ValidationError as error:
        raise HTTPException(422, detail=json.loads(error.json())) from error
    payload = event.model_dump(mode="json")
    payload["fields"] = legacy_fields.model_dump(mode="json")
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    existing = db.get(Evidence, event.event_id)
    if existing:
        if existing.fingerprint != fingerprint:
            raise HTTPException(
                409, "Event identity already used with different content"
            )
        return {"entry": output(db.get(Entry, existing.entry_id), db), "replayed": True}
    alias = db.get(EntryAlias, event.entry_id) if event.entry_id else None
    resolved_id = alias.entry_id if alias else event.entry_id
    entry = (
        db.scalar(select(Entry).where(Entry.id == resolved_id).with_for_update())
        if resolved_id
        else None
    )
    if event.entry_id and entry is None:
        raise HTTPException(404, "Entry not found")
    if entry is None:
        entry = Entry(**event.fields.model_dump(), locked_fields=[])
        entry.card = normalize_card(entry.card)
        if entry.merchant and not entry.category:
            rule = db.get(CategoryRule, entry.merchant.strip().casefold())
            if rule:
                entry.category = rule.category
        db.add(entry)
        db.flush()
    else:
        for key, value in event.fields.model_dump(exclude_unset=True).items():
            if key not in entry.locked_fields:
                if key == "card":
                    value = normalize_card(value)
                setattr(entry, key, value)
        entry.version += 1
        entry.updated_at = datetime.now(UTC)
    db.add(
        Evidence(
            id=event.event_id,
            fingerprint=fingerprint,
            entry_id=entry.id,
            source_url=event.fields.source_url,
            extracted=event.fields.model_dump(mode="json"),
        )
    )
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        existing = db.get(Evidence, event.event_id)
        if existing and existing.fingerprint == fingerprint:
            return {
                "entry": output(db.get(Entry, existing.entry_id), db),
                "replayed": True,
            }
        raise HTTPException(
            409, "Event identity already used with different content"
        ) from error
    db.refresh(entry)
    return {"entry": output(entry, db), "replayed": False}


if (STATIC_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def index():
    if not (STATIC_DIR / "index.html").is_file():
        raise HTTPException(503, "Frontend is not built")
    return FileResponse(STATIC_DIR / "index.html")
