"""Automated changes must be retry-safe, reject stale input and leave a trail."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from test_ledger import client  # noqa: F401  (sets the environment first)

from ledger.main import engine

AGENT = {"Authorization": "Bearer agent-token"}
OWNER = ("ed", "password")


@pytest.fixture
def add(client):  # noqa: F811
    def add(event, **fields):
        response = client.post(
            "/api/ingest",
            headers={"Authorization": "Bearer token"},
            json={"event_id": event, "fields": fields},
        )
        assert response.status_code == 200
        return response.json()["entry"]

    return add


def change(entry, operation="op:1", **extra):
    return {
        "operation_id": operation,
        "reason": "Same invoice number",
        "expected_version": entry["version"],
        **extra,
    }


def merge_body(target, source, operation="op:1"):
    return change(
        target,
        operation,
        source_id=source["id"],
        expected_source_version=source["version"],
    )


def test_merge_retry_is_harmless_and_keeps_what_was_removed(client, add):  # noqa: F811
    a = add("mail:a", merchant="Shop", amount="10.00", currency="GBP")
    b = add("mail:b", merchant="SHOP LTD", amount="10.00", card="Visa 1234")
    body, url = merge_body(a, b), f"/api/entries/{a['id']}/merge"
    first = client.post(url, headers=AGENT, json=body)
    assert first.status_code == 200
    again = client.post(url, headers=AGENT, json=body)
    assert again.status_code == 200 and again.json() == first.json()
    assert client.get(f"/api/entries/{b['id']}", headers=AGENT).json() == first.json()

    (recorded,) = client.get(f"/api/entries/{b['id']}/changes", auth=OWNER).json()
    assert (recorded["actor"], recorded["action"]) == ("agent", "merge")
    assert recorded["reason"] == "Same invoice number"
    target, source = recorded["before"]
    assert target["evidence"] == ["mail:a"] and target["card"] is None
    assert source["evidence"] == ["mail:b"] and source["merchant"] == "SHOP LTD"
    assert source["amount"] == "10.0000"

    reused = {**body, "reason": "Something else"}
    assert client.post(url, headers=AGENT, json=reused).status_code == 409


def test_owner_can_repeat_a_merge_without_an_operation_id(client, add):  # noqa: F811
    a, b, c = add("a"), add("b"), add("c")
    url, body = f"/api/entries/{a['id']}/merge", {"source_id": b["id"]}
    assert client.post(url, auth=OWNER, json=body).status_code == 200
    assert client.post(url, auth=OWNER, json=body).status_code == 200
    # Already merged elsewhere is a conflict, not a silent success.
    other = client.post(f"/api/entries/{c['id']}/merge", auth=OWNER, json=body)
    assert other.status_code == 409 and str(a["id"]) in other.json()["detail"]


@pytest.mark.parametrize("stale", ["target", "source"])
def test_merge_rejects_entries_changed_since_they_were_read(client, add, stale):  # noqa: F811
    a, b = add("a", merchant="Shop"), add("b", merchant="Shop")
    changed = a if stale == "target" else b
    client.patch(
        f"/api/entries/{changed['id']}", auth=OWNER, json={"description": "Mine"}
    )
    response = client.post(
        f"/api/entries/{a['id']}/merge", headers=AGENT, json=merge_body(a, b)
    )
    assert response.status_code == 409
    assert len(client.get("/api/entries", headers=AGENT).json()) == 2


def test_new_evidence_makes_an_earlier_read_stale(client, add):  # noqa: F811
    a = add("a", merchant="Shop")
    client.post(
        "/api/ingest",
        headers={"Authorization": "Bearer token"},
        json={"event_id": "b", "entry_id": a["id"], "fields": {"amount": "2.00"}},
    )
    response = client.post(
        f"/api/entries/{a['id']}/void", headers=AGENT, json=change(a)
    )
    assert response.status_code == 409


def test_void_is_hidden_audited_and_reversible(client, add):  # noqa: F811
    a, b = add("a", merchant="Shop", amount="5.00"), add("b", merchant="Shop")
    url = f"/api/entries/{a['id']}"
    voided = client.post(f"{url}/void", headers=AGENT, json=change(a))
    assert voided.status_code == 200 and voided.json()["voided_at"]
    assert client.post(f"{url}/void", headers=AGENT, json=change(a)).status_code == 200
    listed = client.get("/api/entries", auth=OWNER).json()
    assert [entry["id"] for entry in listed] == [b["id"]]
    everything = client.get("/api/entries?include_voided=true", auth=OWNER).json()
    assert len(everything) == 2
    assert client.patch(url, auth=OWNER, json={"amount": "1.00"}).status_code == 409
    merge = client.post(
        f"/api/entries/{b['id']}/merge", auth=OWNER, json={"source_id": a["id"]}
    )
    assert merge.status_code == 409
    restored = client.post(f"{url}/restore", auth=OWNER, json={}).json()
    assert restored["voided_at"] is None and restored["amount"] == "5.0000"
    actions = [c["action"] for c in client.get(f"{url}/changes", auth=OWNER).json()]
    assert actions == ["void", "restore"]


def test_agent_edits_are_audited_and_do_not_set_category_rules(client, add):  # noqa: F811
    a = add("a", merchant="Shop", amount="10.00")
    url = f"/api/entries/{a['id']}"
    body = change(a, amount="12.50", category="Food")
    first = client.patch(url, headers=AGENT, json=body)
    assert first.status_code == 200
    assert first.json()["amount"] == "12.5000"
    assert set(first.json()["locked_fields"]) == {"amount", "category"}
    assert client.patch(url, headers=AGENT, json=body).json() == first.json()
    (recorded,) = client.get(f"{url}/changes", auth=OWNER).json()
    assert recorded["before"][0]["amount"] == "10.0000"
    assert add("b", merchant="Shop")["category"] is None


def test_merge_keeps_a_manual_correction_protected(client, add):  # noqa: F811
    a, b = add("a", merchant="Shop"), add("b", merchant="Shop")
    client.patch(f"/api/entries/{b['id']}", auth=OWNER, json={"amount": "3.00"})
    merged = client.post(
        f"/api/entries/{a['id']}/merge", auth=OWNER, json={"source_id": b["id"]}
    ).json()
    assert merged["amount"] == "3.0000" and "amount" in merged["locked_fields"]


def test_agent_token_is_limited_and_must_explain_itself(client, add):  # noqa: F811
    a, b = add("a"), add("b")
    assert client.post("/api/entries", headers=AGENT, json={}).status_code == 403
    assert client.post("/api/ingest", headers=AGENT, json={}).status_code == 401
    assert client.get("/", headers=AGENT).status_code == 401
    ingest = {"Authorization": "Bearer token"}
    assert client.get("/api/entries", headers=ingest).status_code == 401
    full = merge_body(a, b)
    for missing in (
        "operation_id",
        "reason",
        "expected_version",
        "expected_source_version",
    ):
        body = {key: value for key, value in full.items() if key != missing}
        response = client.post(
            f"/api/entries/{a['id']}/merge", headers=AGENT, json=body
        )
        assert response.status_code == 422 and missing in response.json()["detail"]
    assert client.get("/api/entries/999", headers=AGENT).status_code == 404


def test_agent_access_is_off_without_a_token(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr("ledger.main.AGENT_TOKEN", "")
    for header in ("Bearer ", "Bearer agent-token"):
        response = client.get("/api/entries", headers={"Authorization": header})
        assert response.status_code == 401


@pytest.mark.skipif(
    engine.dialect.name != "postgresql", reason="needs PostgreSQL row locks"
)
def test_concurrent_merges_apply_once(client, add):  # noqa: F811
    for round_ in range(10):
        a, b = add(f"a{round_}"), add(f"b{round_}")
        forward = (a["id"], merge_body(a, b, f"forward:{round_}"))
        backward = (b["id"], merge_body(b, a, f"backward:{round_}"))
        with ThreadPoolExecutor(8) as pool:
            codes = list(
                pool.map(
                    lambda job: (
                        job[0],
                        client.post(
                            f"/api/entries/{job[0]}/merge", headers=AGENT, json=job[1]
                        ).status_code,
                    ),
                    [forward, backward] * 4,
                )
            )
        winners = {target for target, code in codes if code == 200}
        assert len(winners) == 1
        assert all(
            code == (200 if target in winners else 409) for target, code in codes
        )
        entry = client.get(f"/api/entries/{a['id']}", headers=AGENT).json()
        assert len(entry["evidence"]) == 2
