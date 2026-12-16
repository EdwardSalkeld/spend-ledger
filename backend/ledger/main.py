import base64
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import create_engine, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .cards import normalize_card
from .db import CategoryRule, Entry, EntryAlias, Evidence
from .schemas import Fields, Ingest, LegacyFields, Merge, Patch

DATABASE_URL = os.environ.get(
    "LEDGER_DATABASE_URL", "postgresql+psycopg://localhost/spend_ledger"
)
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
UI_USER = os.environ.get("LEDGER_UI_USER", "")
UI_PASSWORD = os.environ.get("LEDGER_UI_PASSWORD", "")
INGEST_TOKEN = os.environ.get("LEDGER_INGEST_TOKEN", "")
STATIC_DIR = Path(os.environ.get("LEDGER_STATIC_DIR", "../frontend/dist"))


@asynccontextmanager
async def lifespan(_app):
    if not UI_USER or not UI_PASSWORD or not INGEST_TOKEN:
        raise RuntimeError(
            "LEDGER_UI_USER, LEDGER_UI_PASSWORD and LEDGER_INGEST_TOKEN are required"
        )
    yield


app = FastAPI(title="Spend Ledger", lifespan=lifespan)


@app.middleware("http")
async def auth(request: Request, call_next):
    header = request.headers.get("authorization", "")
    ok = False
    if request.url.path == "/api/ingest":
        ok = bool(INGEST_TOKEN) and hmac.compare_digest(
            header.encode(), ("Bearer " + INGEST_TOKEN).encode()
        )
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


@app.get("/api/entries")
def list_entries(db: DBSession):
    entries = db.scalars(
        select(Entry).order_by(Entry.date.desc().nulls_last(), Entry.id.desc())
    ).all()
    return [output(entry, db) for entry in entries]


@app.post("/api/entries", status_code=201)
def create_entry(fields: Fields, db: DBSession):
    entry = Entry(**fields.model_dump(), locked_fields=list(fields.model_fields_set))
    entry.card = normalize_card(entry.card)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return output(entry, db)


@app.patch("/api/entries/{entry_id}")
def edit_entry(entry_id: int, patch: Patch, db: DBSession):
    entry = db.scalar(select(Entry).where(Entry.id == entry_id).with_for_update())
    if entry is None:
        raise HTTPException(404, "Entry not found")
    values = Fields.model_validate(entry).model_dump()
    changes = patch.model_dump(exclude_unset=True)
    try:
        validated = Fields(**{**values, **changes})
    except ValidationError as error:
        raise HTTPException(422, detail=json.loads(error.json())) from error
    for key in changes:
        setattr(entry, key, getattr(validated, key))
    if "card" in changes:
        entry.card = normalize_card(entry.card)
    if "category" in changes and entry.merchant:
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
    entry.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(entry)
    return output(entry, db)


@app.post("/api/entries/{entry_id}/merge")
def merge_entry(entry_id: int, merge: Merge, db: DBSession):
    if entry_id == merge.source_id:
        raise HTTPException(422, "Choose a different source entry")
    entries = db.scalars(
        select(Entry)
        .where(Entry.id.in_([entry_id, merge.source_id]))
        .order_by(Entry.id)
        .with_for_update()
    ).all()
    by_id = {entry.id: entry for entry in entries}
    if entry_id not in by_id or merge.source_id not in by_id:
        raise HTTPException(404, "Entry not found")
    target, source = by_id[entry_id], by_id[merge.source_id]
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
    target.updated_at = datetime.now(UTC)
    db.flush()
    db.delete(source)
    db.commit()
    db.refresh(target)
    return output(target, db)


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
