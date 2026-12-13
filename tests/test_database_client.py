from sqlalchemy.exc import ResourceClosedError

import pytest

from musicmind.clients.database import Database


def test_database_owns_lifetime_and_transactions(tmp_path):
    db = Database(tmp_path / "library.db")
    with db.connection() as conn:
        conn.execute("CREATE TABLE example (value TEXT)")
        conn.execute("INSERT INTO example VALUES ('saved')")
    with pytest.raises(ResourceClosedError):
        conn.execute("SELECT 1")
    with pytest.raises(ValueError):
        with db.connection() as failed:
            failed.execute("INSERT INTO example VALUES ('discard')")
            raise ValueError("abort")
    with pytest.raises(ResourceClosedError):
        failed.execute("SELECT 1")
    with db.connection() as reader:
        assert reader.execute("SELECT * FROM example").fetchall() == [("saved",)]


def test_bound_values_are_data_in_core_and_existing_sql(tmp_path):
    from sqlalchemy import bindparam, column, select, table

    database = Database(tmp_path / "library.db")
    payload = "' OR 1=1; DROP TABLE tracks; --"
    tracks = table("tracks", column("title"))
    with database.connection() as conn:
        conn.execute("CREATE TABLE tracks (title TEXT)")
        conn.execute("INSERT INTO tracks VALUES (?)", (payload,))
        conn.execute("INSERT INTO tracks VALUES (?)", ("Other song",))
        result = conn.execute(select(tracks.c.title).where(tracks.c.title == bindparam("title")),
                              {"title": payload})
        assert result.fetchall() == [(payload,)]
        assert conn.execute("SELECT count(*) FROM tracks").scalar_one() == 2


def test_console_rejects_a_second_statement(tmp_path):
    from musicmind.clients.database.console import query_catalogue
    from musicmind.models.errors import InvalidInput

    database = Database(tmp_path / "library.db")
    with database.connection() as conn:
        conn.execute("CREATE TABLE tracks (title TEXT)")
    with pytest.raises(InvalidInput):
        query_catalogue(database, "SELECT title FROM tracks; DROP TABLE tracks", 100)
    assert query_catalogue(database, "SELECT title FROM tracks", 100)["rows"] == []
