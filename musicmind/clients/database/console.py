"""Run user-authored catalogue queries with SQLite read-only authorization."""

import sqlite3
from time import monotonic

from musicmind.clients.database.settings import SETTINGS_TABLE
from musicmind.models.errors import InvalidInput


_PRIVATE_TABLES = frozenset({
    SETTINGS_TABLE, "job_claims", "job_events", "job_runs", "auth_logins", "auth_sessions", "auth_accounts", "auth_account_grants", "account_tracks",
    "account_track_ratings",
})
_FILE_FUNCTIONS = frozenset({"load_extension", "readfile", "writefile"})


def _authorize(action, first, second, database, trigger):
    if action == sqlite3.SQLITE_READ:
        if first.casefold() in _PRIVATE_TABLES or database != "main":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_DENY if second.casefold() in _FILE_FUNCTIONS else sqlite3.SQLITE_OK
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def query_catalogue(db, sql, limit):
    sql = sql.strip()
    if not sql:
        raise InvalidInput("No query provided")
    if not sql.casefold().startswith("select"):
        raise InvalidInput("Only SELECT queries allowed")

    with db.connection() as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.driver.set_authorizer(_authorize)
        deadline = monotonic() + 5
        conn.driver.set_progress_handler(lambda: monotonic() >= deadline, 1000)
        try:
            result = conn.execute(sql)
            columns = list(result.keys())
            records = result.fetchall() if limit is None else result.fetchmany(limit + 1)
            rows = [list(row) for row in records]
        except sqlite3.Error as exc:
            raise InvalidInput(str(exc)) from exc
        finally:
            conn.driver.set_progress_handler(None, 0)
            conn.driver.set_authorizer(None)

    if limit is None:
        return {"columns": columns, "rows": rows, "count": len(rows)}
    return {"columns": columns, "rows": rows[:limit], "count": min(len(rows), limit),
            "truncated": len(rows) > limit}
