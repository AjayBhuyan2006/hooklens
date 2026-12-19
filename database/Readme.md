# database/

`schema.sql` is the empty HookLens database structure (tables, indexes, constraints), no data.

**The real source of truth is `alembic/versions/`.** Use `alembic upgrade head` whenever you can.
Use `schema.sql` only when you cannot run Alembic, for example to prepare an empty hosted database
in a web SQL console:

```powershell
# into an EMPTY database (replace the connection details)
psql "postgresql://USER:PASSWORD@HOST:5432/DBNAME" -f database/schema.sql
```

Afterwards the app and `alembic upgrade head` work normally.

## Keep it up to date
After you add a migration, regenerate the file: create a throw-away empty database, run
`alembic upgrade head` against it, then `pg_dump --schema-only --no-owner --no-privileges` it,
and update the revision on the last line. (Or ask for help; the header of the file shows the exact method.)

## Never put in this folder
Data dumps (`pg_dump` without `--schema-only`), backups, or anything with real users, captured
requests or passwords. They are blocked by `.gitignore` (`*.dump`, `*.sql.gz`, `backups/`).
