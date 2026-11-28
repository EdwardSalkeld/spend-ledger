import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from ledger.db import Base

config = context.config
config.set_main_option(
    "sqlalchemy.url",
    os.environ.get(
        "LEDGER_DATABASE_URL", config.get_main_option("sqlalchemy.url")
    ).replace("%", "%%"),
)
target_metadata = Base.metadata

if context.is_offline_mode():
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
