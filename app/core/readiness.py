"""Readiness: can this process serve traffic right now?

/health answers "is the process alive" and never touches the database.
/ready answers "can it do its job": the database is reachable AND its schema is
at the newest migration. A new version started before `alembic upgrade head`
therefore reports "not ready" instead of failing on the first real request.
"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def expected_revision() -> str:
    """The newest migration shipped with this code."""
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
    return ScriptDirectory.from_config(config).get_current_head()


def check(engine: Engine) -> dict[str, str]:
    """Returns {"database": "ok"|"error", "schema": "ok"|"outdated"|"unknown"}.

    Never includes error messages: they can contain connection details.
    """
    result = {"database": "error", "schema": "unknown"}
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            result["database"] = "ok"
            current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
        result["schema"] = "ok" if current == expected_revision() else "outdated"
    except Exception:  # unreachable database, missing table, ...
        if result["database"] == "ok":
            result["schema"] = "outdated"  # reachable, but no migration table yet
    return result
