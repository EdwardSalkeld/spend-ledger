"""Normalize common masked-card labels; preserve originals for rollback."""

import re

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

CARD_LABEL = re.compile(
    r"^\s*(?:(?:visa|mastercard|credit\s+card|debit\s+card|card)"
    r"(?:\s+ending(?:\s+in)?\s*|[\s•*xX-]*))?(\d{4})\s*$",
    re.IGNORECASE,
)


def upgrade():
    op.create_table(
        "card_label_migration_backup",
        sa.Column("entry_id", sa.Integer, primary_key=True),
        sa.Column("original", sa.String(100), nullable=False),
        sa.Column("normalized", sa.String(100), nullable=False),
    )
    db = op.get_bind()
    rows = db.execute(sa.text("SELECT id, card FROM entries WHERE card IS NOT NULL"))
    for entry_id, card in rows:
        match = CARD_LABEL.fullmatch(card)
        if match and (normalized := f"Card ending {match.group(1)}") != card:
            db.execute(
                sa.text(
                    "INSERT INTO card_label_migration_backup (entry_id, original, normalized) VALUES (:id, :original, :normalized)"
                ),
                {"id": entry_id, "original": card, "normalized": normalized},
            )
            db.execute(
                sa.text("UPDATE entries SET card=:normalized WHERE id=:id"),
                {"normalized": normalized, "id": entry_id},
            )


def downgrade():
    db = op.get_bind()
    rows = db.execute(
        sa.text(
            "SELECT entry_id, original, normalized FROM card_label_migration_backup"
        )
    )
    for entry_id, original, normalized in rows:
        db.execute(
            sa.text(
                "UPDATE entries SET card=:original WHERE id=:id AND card=:normalized"
            ),
            {"original": original, "id": entry_id, "normalized": normalized},
        )
    op.drop_table("card_label_migration_backup")
