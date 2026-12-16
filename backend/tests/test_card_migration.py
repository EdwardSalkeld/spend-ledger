from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text


def test_existing_card_labels_migrate_and_restore_without_overwriting_edits(
    tmp_path, monkeypatch
):
    root = Path(__file__).resolve().parents[1]
    database_url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.setenv("LEDGER_DATABASE_URL", database_url)
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(config, "0001")
    engine = create_engine(database_url)
    with engine.begin() as db:
        for entry_id, card in [
            (1, "Visa-2756"),
            (2, "CARD •••• 2756"),
            (3, "Starling Bank Limited ••13"),
        ]:
            db.execute(
                text(
                    "INSERT INTO entries (id, card, status, kind, needs_review, locked_fields, created_at, updated_at) VALUES (:id, :card, 'unknown', 'payment', 1, '[]', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"id": entry_id, "card": card},
            )
    command.upgrade(config, "head")
    with engine.begin() as db:
        assert db.execute(
            text("SELECT card FROM entries ORDER BY id")
        ).scalars().all() == [
            "Card ending 2756",
            "Card ending 2756",
            "Starling Bank Limited ••13",
        ]
        db.execute(text("UPDATE entries SET card='My edit' WHERE id=2"))
    command.downgrade(config, "0001")
    with engine.begin() as db:
        assert db.execute(
            text("SELECT card FROM entries ORDER BY id")
        ).scalars().all() == ["Visa-2756", "My edit", "Starling Bank Limited ••13"]
    engine.dispose()
