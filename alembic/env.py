from logging.config import fileConfig

from sqlalchemy import create_engine, pool
from sqlmodel import SQLModel

# Importing the models package registers every table on SQLModel.metadata.
# Without this import, autogenerate would see an empty schema.
import app.models  # noqa: F401
from alembic import context
from app.core.config import get_settings

config = context.config

# Tests set configure_logger=False so running migrations does not replace the
# test runner's logging setup.
if config.config_file_name is not None and config.attributes.get(
    "configure_logger", True
):
    fileConfig(config.config_file_name)

# The metadata Alembic compares against the real database.
target_metadata = SQLModel.metadata

# Credentials come from .env / environment variables, never from alembic.ini.
database_url = get_settings().database_url


def run_migrations_offline() -> None:
    """Generate SQL without connecting to the database (alembic upgrade --sql)."""
    context.configure(
        url=database_url.render_as_string(hide_password=False),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connect to the database and apply migrations."""
    connectable = create_engine(database_url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
