import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "category_rules",
        sa.Column("merchant", sa.String(200), primary_key=True),
        sa.Column("category", sa.String(100), nullable=False),
    )
    op.create_table(
        "entries",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("merchant", sa.String(200)),
        sa.Column("description", sa.String(500)),
        sa.Column("amount", sa.Numeric(18, 4)),
        sa.Column("currency", sa.String(3)),
        sa.Column("date", sa.Date),
        sa.Column("category", sa.String(100)),
        sa.Column("card", sa.String(100)),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("source_url", sa.Text),
        sa.Column("needs_review", sa.Boolean, nullable=False),
        sa.Column("locked_fields", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sqlite_autoincrement=True,
    )
    op.create_table(
        "evidence",
        sa.Column("id", sa.String(300), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("entry_id", sa.Integer, sa.ForeignKey("entries.id"), nullable=False),
        sa.Column("source_url", sa.Text),
        sa.Column("extracted", sa.JSON, nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "entry_aliases",
        sa.Column("old_id", sa.Integer, primary_key=True),
        sa.Column("entry_id", sa.Integer, sa.ForeignKey("entries.id"), nullable=False),
    )


def downgrade():
    op.drop_table("entry_aliases")
    op.drop_table("evidence")
    op.drop_table("entries")
    op.drop_table("category_rules")
