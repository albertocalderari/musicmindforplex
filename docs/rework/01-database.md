# 01 · Database ownership

**Owner** Integration. Start with [schema initialization](../../musicmind/db/schema.py), the [CLI](../../musicmind_cli/cli.py) and the direct SQLite callers identified by the architecture review.

1. Implement `musicmind.clients.database.build(path)`. The client owns opening, commit, rollback and close. Give every operation its own connection, with bounded lock waits. Keep external requests outside write transactions.
2. Inject the client through builders. Move connection handling out of handlers, command modules and business logic. Keep specialized SQL with database adapters. Preserve existing data, timeouts, row factories and intentional intermediate commits in batch work.
3. Centralize repeatable schema setup for empty and existing files, including play history, daily decisions, job storage and settings. Preserve the existing offline `db init` operation. Avoid importing network clients in migration code.
4. Verify rollback and close on exceptions, repeat migrations on seeded data, and concurrent worker log writes while readers poll. Inventory remaining direct opens with `rg 'sqlite3\.connect' musicmind musicmind_cli musicmind_ui web`.

**Handoff** Give 02, 04, 06 and 08 the database client and schema registration point. Run the database and CLI tests before the combined suite. Use temporary databases throughout.
