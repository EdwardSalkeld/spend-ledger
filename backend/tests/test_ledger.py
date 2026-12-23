import os

os.environ["LEDGER_DATABASE_URL"] = os.environ.get(
    "LEDGER_TEST_DATABASE_URL", "sqlite:///./ledger-test.db"
)
os.environ["LEDGER_UI_USER"] = "ed"
os.environ["LEDGER_UI_PASSWORD"] = "password"
os.environ["LEDGER_INGEST_TOKEN"] = "token"
os.environ["LEDGER_AGENT_TOKEN"] = "agent-token"

import pytest
from fastapi.testclient import TestClient

from ledger.db import Base
from ledger.main import app, engine


@pytest.fixture
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as client:
        yield client
    Base.metadata.drop_all(engine)


def test_ingestion_idempotency_and_manual_corrections(client):
    token = {"Authorization": "Bearer token"}
    first = {
        "event_id": "mail:1",
        "fields": {
            "merchant": "Shop",
            "amount": "12.34",
            "currency": "GBP",
            "status": "ordered",
        },
    }
    result = client.post("/api/ingest", headers=token, json=first)
    assert result.status_code == 200
    entry = result.json()["entry"]
    assert client.post("/api/ingest", headers=token, json=first).json()["replayed"]
    assert (
        client.post(
            "/api/ingest",
            headers=token,
            json={**first, "fields": {"merchant": "Other"}},
        ).status_code
        == 409
    )
    changed = client.patch(
        f"/api/entries/{entry['id']}",
        auth=("ed", "password"),
        json={"merchant": "My Shop", "category": "Food"},
    )
    assert changed.status_code == 200
    second = {
        "event_id": "mail:2",
        "entry_id": entry["id"],
        "fields": {"merchant": "SHOP", "status": "paid"},
    }
    updated = client.post("/api/ingest", headers=token, json=second).json()["entry"]
    assert updated["merchant"] == "My Shop"
    assert updated["category"] == "Food"
    assert "status" not in updated and "kind" not in updated
    assert len(updated["evidence"]) == 2
    third = client.post(
        "/api/ingest",
        headers=token,
        json={"event_id": "mail:3", "fields": {"merchant": "my shop"}},
    )
    assert third.json()["entry"]["category"] == "Food"
    assert (
        client.patch(
            f"/api/entries/{entry['id']}",
            auth=("ed", "password"),
            json={"status": "paid"},
        ).status_code
        == 422
    )


def test_authentication_and_card_validation(client):
    assert client.get("/api/entries").status_code == 401
    assert (
        client.post(
            "/api/entries", auth=("ed", "password"), json={"amount": 12.34}
        ).status_code
        == 422
    )
    assert (
        client.post("/api/ingest", auth=("ed", "password"), json={}).status_code == 401
    )
    assert (
        client.get(
            "/api/entries", headers={"Authorization": "Bearer token"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/entries",
            auth=("ed", "password"),
            json={"card": "1234 5678 9012 3456"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/entries", auth=("ed", "password"), json={"card": "Visa 3456"}
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/entries",
            auth=("ed", "password"),
            json={"source_url": "javascript:alert(1)"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/entries",
            auth=("ed", "password"),
            headers={"Origin": "https://evil.example"},
            json={},
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "label",
    [
        "CARD •••• 2756",
        "Visa 2756",
        "Visa-2756",
        "Credit Card 2756",
        "Credit card ending in 2756",
        "Card ending 2756",
        "2756",
    ],
)
def test_card_labels_are_normalized_and_event_replay_is_unchanged(client, label):
    token = {"Authorization": "Bearer token"}
    payload = {"event_id": "card:1", "fields": {"card": label}}
    first = client.post("/api/ingest", headers=token, json=payload)
    assert first.status_code == 200
    assert first.json()["entry"]["card"] == "Card ending 2756"
    assert client.post("/api/ingest", headers=token, json=payload).json()["replayed"]
    assert (
        client.post(
            "/api/ingest",
            headers=token,
            json={
                "event_id": "card:1",
                "fields": {"card": "Visa 2756" if label != "Visa 2756" else "2756"},
            },
        ).status_code
        == 409
    )
    entry_id = first.json()["entry"]["id"]
    edited = client.patch(
        f"/api/entries/{entry_id}", auth=("ed", "password"), json={"card": "Visa-2756"}
    )
    assert edited.json()["card"] == "Card ending 2756"
    assert "card" in edited.json()["locked_fields"]
    updated = client.post(
        "/api/ingest",
        headers=token,
        json={
            "event_id": "card:2",
            "entry_id": entry_id,
            "fields": {"card": "Visa 1111"},
        },
    )
    assert updated.json()["entry"]["card"] == "Card ending 2756"


def test_unknown_and_partial_card_labels_are_preserved(client):
    for label in ["Starling Bank Limited ••13", "Corporate card", None]:
        response = client.post(
            "/api/entries", auth=("ed", "password"), json={"card": label}
        )
        assert response.status_code == 201
        assert response.json()["card"] == label


def test_explicit_merge_keeps_evidence_and_redirects_old_ids(client):
    token = {"Authorization": "Bearer token"}
    a = client.post(
        "/api/ingest",
        headers=token,
        json={"event_id": "mail:a", "fields": {"merchant": "Shop", "amount": "10.00"}},
    ).json()["entry"]
    b = client.post(
        "/api/ingest",
        headers=token,
        json={
            "event_id": "mail:b",
            "fields": {"merchant": "SHOP", "description": "Coffee"},
        },
    ).json()["entry"]
    client.patch(
        f"/api/entries/{a['id']}",
        auth=("ed", "password"),
        json={"description": "My description"},
    )
    result = client.post(
        f"/api/entries/{a['id']}/merge",
        auth=("ed", "password"),
        json={"source_id": b["id"]},
    )
    assert result.status_code == 200
    assert result.json()["description"] == "My description"
    assert len(result.json()["evidence"]) == 2
    later = client.post(
        "/api/ingest",
        headers=token,
        json={"event_id": "mail:c", "entry_id": b["id"], "fields": {"status": "paid"}},
    )
    assert later.json()["entry"]["id"] == a["id"]
    assert len(later.json()["entry"]["evidence"]) == 3
    replay = client.post(
        "/api/ingest",
        headers=token,
        json={
            "event_id": "mail:b",
            "fields": {"merchant": "SHOP", "description": "Coffee"},
        },
    )
    assert replay.json()["replayed"] and replay.json()["entry"]["id"] == a["id"]


def test_replays_existing_legacy_event_without_exposing_old_fields(client):
    import hashlib
    import json

    from sqlalchemy.orm import Session

    from ledger.db import Entry, Evidence
    from ledger.schemas import LegacyFields

    fields = {
        "merchant": "Shop",
        "amount": "10.00",
        "status": "ordered",
        "kind": "commitment",
    }
    payload = {
        "event_id": "mail:legacy",
        "entry_id": None,
        "fields": LegacyFields(**fields).model_dump(mode="json"),
    }
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with Session(engine) as db:
        entry = Entry(
            merchant="Shop",
            status="ordered",
            kind="commitment",
            locked_fields=["status"],
        )
        db.add(entry)
        db.flush()
        db.add(
            Evidence(
                id="mail:legacy",
                fingerprint=fingerprint,
                entry_id=entry.id,
                extracted=payload["fields"],
            )
        )
        db.commit()
    result = client.post(
        "/api/ingest",
        headers={"Authorization": "Bearer token"},
        json={"event_id": "mail:legacy", "fields": fields},
    )
    assert result.status_code == 200 and result.json()["replayed"]
    assert (
        "status" not in result.json()["entry"] and "kind" not in result.json()["entry"]
    )
    assert "status" not in result.json()["entry"]["locked_fields"]
