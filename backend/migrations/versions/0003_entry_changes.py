"""Add entry versions, reversible voiding and an audit trail of changes."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "entries",
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    op.add_column("entries", sa.Column("voided_at", sa.DateTime(timezone=True)))
    # Entry ids are deliberately not foreign keys: a merge removes its source,
    # and the record of that change must outlive it.
    op.create_table(
        "entry_changes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("operation_id", sa.String(200), unique=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("actor", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(1000)),
        sa.Column("entry_id", sa.Integer, nullable=False, index=True),
        sa.Column("source_id", sa.Integer, index=True),
        sa.Column("before", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("entry_changes")
    op.drop_column("entries", "voided_at")
    op.drop_column("entries", "version")
