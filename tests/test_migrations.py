from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect
from sqlmodel import SQLModel


def test_migrated_schema_matches_the_models(database_engine: Engine) -> None:
    """Fails if a model was changed without creating a migration."""
    with database_engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)

    assert differences == []


def test_captures_table_has_body_columns(database_engine: Engine) -> None:
    columns = {column["name"] for column in inspect(database_engine).get_columns("captures")}

    assert {"body", "body_size"} <= columns


def test_hooks_from_before_phase_8_survive_the_upgrade_without_an_owner(database_engine: Engine) -> None:
    """Downgrade to the Phase 7 schema, add a hook the old way, upgrade again."""
    from alembic.config import Config
    from sqlalchemy import text

    from alembic import command
    from tests.conftest import PROJECT_ROOT

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["configure_logger"] = False
    command.downgrade(config, "d7e2b5a91c34")
    try:
        columns = {c["name"] for c in inspect(database_engine).get_columns("hooks")}
        assert "user_id" not in columns and "users" not in inspect(database_engine).get_table_names()
        with database_engine.begin() as connection:
            connection.execute(
                text("INSERT INTO hooks (token, name, is_active, created_at) VALUES ('legacy-token', 'old', true, now())")
            )

        command.upgrade(config, "head")

        with database_engine.connect() as connection:
            row = connection.execute(
                text("SELECT user_id, signing_secret_encrypted, signature_required FROM hooks WHERE token = 'legacy-token'")
            ).one()
        assert tuple(row) == (None, None, False)  # kept, unowned, no signature requirement
    finally:
        command.upgrade(config, "head")
        with database_engine.begin() as connection:
            connection.execute(text("DELETE FROM hooks WHERE token = 'legacy-token'"))


def test_existing_users_keep_their_password_and_are_trusted_after_the_upgrade(database_engine: Engine) -> None:
    """Downgrade to the schema before sessions/Google, add a user the old way,
    upgrade again: the user and the password hash must be untouched."""
    from alembic.config import Config
    from sqlalchemy import text

    from alembic import command
    from tests.conftest import PROJECT_ROOT

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["configure_logger"] = False
    command.downgrade(config, "e8a3c6d10b52")
    try:
        old_columns = {c["name"] for c in inspect(database_engine).get_columns("users")}
        assert "google_id" not in old_columns and "email_verified" not in old_columns
        tables = inspect(database_engine).get_table_names()
        assert "auth_sessions" not in tables and "email_verification_tokens" not in tables
        with database_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (email, password_hash, is_active, created_at)"
                    " VALUES ('before@example.com', 'argon2-hash-from-before', true, now())"
                )
            )

        command.upgrade(config, "head")

        with database_engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT password_hash, auth_provider, google_id, email_verified, email_verified_at, is_active"
                    " FROM users WHERE email = 'before@example.com'"
                )
            ).one()
        assert tuple(row) == ("argon2-hash-from-before", "password", None, True, None, True)

        with database_engine.begin() as connection:  # new rows start unverified
            connection.execute(
                text("INSERT INTO users (email, auth_provider, is_active, created_at) VALUES ('after@example.com', 'password', true, now())")
            )
            created = connection.execute(
                text("SELECT email_verified, auth_provider FROM users WHERE email = 'after@example.com'")
            ).one()
        assert created[0] is False
    finally:
        command.upgrade(config, "head")
        with database_engine.begin() as connection:
            connection.execute(text("DELETE FROM users WHERE email IN ('before@example.com', 'after@example.com')"))


def test_the_new_tables_and_unique_indexes_exist(database_engine: Engine) -> None:
    inspector = inspect(database_engine)
    assert {"auth_sessions", "email_verification_tokens"} <= set(inspector.get_table_names())
    unique_by_table = {
        "auth_sessions": {tuple(i["column_names"]) for i in inspector.get_indexes("auth_sessions") if i["unique"]},
        "email_verification_tokens": {
            tuple(i["column_names"]) for i in inspector.get_indexes("email_verification_tokens") if i["unique"]
        },
    }
    assert ("token_hash",) in unique_by_table["auth_sessions"]
    assert ("token_hash",) in unique_by_table["email_verification_tokens"]
    constraints = {tuple(c["column_names"]) for c in inspector.get_unique_constraints("users")}
    assert ("google_id",) in constraints and ("email",) in constraints | {
        tuple(i["column_names"]) for i in inspector.get_indexes("users") if i["unique"]
    }


def test_the_search_migration_backfills_content_type_and_keeps_data_both_ways(database_engine: Engine) -> None:
    """Downgrade below the Phase 9B migration, insert an old-style capture, upgrade again."""
    from alembic.config import Config
    from sqlalchemy import text

    from alembic import command
    from tests.conftest import PROJECT_ROOT

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["configure_logger"] = False
    command.downgrade(config, "f1b4d7a92c60")
    try:
        columns = {c["name"] for c in inspect(database_engine).get_columns("captures")}
        assert not {"content_type", "event_name"} & columns
        assert "retention_runs" not in inspect(database_engine).get_table_names()
        assert "retention_days" not in {c["name"] for c in inspect(database_engine).get_columns("users")}
        with database_engine.begin() as connection:
            hook_id = connection.execute(
                text("INSERT INTO hooks (token, name, is_active, created_at) VALUES ('mig-token', 'm', true, now()) RETURNING id")
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO captures (hook_id, method, path, query_params, headers, body, body_size, ip_address, received_at) "
                    "VALUES (:h, 'POST', '/hook/mig-token', '{}'::jsonb, "
                    "'{\"content-type\": \"Application/JSON; charset=utf-8\", \"x-github-event\": \"push\"}'::jsonb, "
                    "'\\x7b7d'::bytea, 2, '1.2.3.4', now())"
                ),
                {"h": hook_id},
            )

        command.upgrade(config, "head")

        with database_engine.connect() as connection:
            row = connection.execute(
                text("SELECT content_type, event_name, body_size FROM captures WHERE hook_id = :h"), {"h": hook_id}
            ).one()
        assert tuple(row) == ("application/json", "push", 2)  # backfilled from the stored headers, data intact
        indexes = {i["name"] for i in inspect(database_engine).get_indexes("captures")}
        assert "ix_captures_received_at_id" in indexes
        job_indexes = {i["name"] for i in inspect(database_engine).get_indexes("delivery_jobs")}
        assert {"ix_delivery_jobs_capture_id_id", "ix_delivery_jobs_created_at"} <= job_indexes
        assert "ix_delivery_jobs_capture_id" not in job_indexes
    finally:
        command.upgrade(config, "head")
        with database_engine.begin() as connection:
            connection.execute(text("DELETE FROM hooks WHERE token = 'mig-token'"))


def test_the_code_migration_adds_the_attempt_counter_and_drops_only_unused_links(database_engine: Engine) -> None:
    """Downgrade to before the 4-digit codes, leave an old used and an old unused link,
    upgrade again: the counter column appears, the unused LINK is gone (it can no
    longer be used), the used history row and the user stay."""
    from alembic.config import Config
    from sqlalchemy import text

    from alembic import command
    from tests.conftest import PROJECT_ROOT

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["configure_logger"] = False
    command.downgrade(config, "a9c3e5b71d24")
    try:
        columns = {c["name"] for c in inspect(database_engine).get_columns("email_verification_tokens")}
        assert "attempts" not in columns
        with database_engine.begin() as connection:
            user_id = connection.execute(
                text(
                    "INSERT INTO users (email, password_hash, auth_provider, email_verified, is_active, created_at) "
                    "VALUES ('mig-code@example.com', 'x', 'password', false, true, now()) RETURNING id"
                )
            ).scalar_one()
            for token_hash, used in (("a" * 64, "now()"), ("b" * 64, "NULL")):
                connection.execute(
                    text(
                        "INSERT INTO email_verification_tokens (user_id, token_hash, created_at, expires_at, used_at) "
                        f"VALUES (:u, :h, now(), now() + interval '1 day', {used})"
                    ),
                    {"u": user_id, "h": token_hash},
                )

        command.upgrade(config, "head")

        assert "attempts" in {c["name"] for c in inspect(database_engine).get_columns("email_verification_tokens")}
        with database_engine.connect() as connection:
            rows = connection.execute(
                text("SELECT token_hash, attempts FROM email_verification_tokens WHERE user_id = :u"), {"u": user_id}
            ).all()
            assert [(r[0], r[1]) for r in rows] == [("a" * 64, 0)]  # used row kept, unused link removed
            assert connection.execute(text("SELECT count(*) FROM users WHERE id = :u"), {"u": user_id}).scalar_one() == 1
    finally:
        command.upgrade(config, "head")
        with database_engine.begin() as connection:
            connection.execute(text("DELETE FROM users WHERE email = 'mig-code@example.com'"))


def test_the_password_reset_migration_creates_and_removes_its_table(database_engine: Engine) -> None:
    from alembic.config import Config

    from alembic import command
    from tests.conftest import PROJECT_ROOT

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["configure_logger"] = False
    command.downgrade(config, "b5d8f2a61c93")
    try:
        assert "password_reset_codes" not in inspect(database_engine).get_table_names()
    finally:
        command.upgrade(config, "head")
    inspector = inspect(database_engine)
    assert {"id", "user_id", "code_hash", "created_at", "expires_at", "used_at", "attempts"} == {
        c["name"] for c in inspector.get_columns("password_reset_codes")
    }
    assert any(i["unique"] and i["column_names"] == ["code_hash"] for i in inspector.get_indexes("password_reset_codes"))
    assert inspector.get_foreign_keys("password_reset_codes")[0]["options"].get("ondelete") == "CASCADE"
