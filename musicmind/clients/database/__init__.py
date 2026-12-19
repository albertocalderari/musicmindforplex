"""SQLAlchemy connections for the existing SQLite database."""

from contextlib import contextmanager
from os import fspath
from pathlib import Path
import sqlite3

from sqlalchemy import URL, create_engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool


class Database:
    def __init__(self, path: str | Path):
        self.path = fspath(path)
        self._engine = create_engine(
            URL.create("sqlite+pysqlite", database=self.path),
            poolclass=NullPool,
            hide_parameters=True,
        )

    @contextmanager
    def connection(self, timeout: float = 30):
        with self._engine.connect() as connection:
            # The timeout also applies to explicit BEGIN IMMEDIATE in job admission.
            with SQLiteConnection(connection) as session:
                milliseconds = round(timeout * 1000)
                session.execute(f"PRAGMA busy_timeout = {milliseconds}")
                yield session


class SQLiteConnection:
    """Execute Core and existing parameterized SQLite statements on one transaction."""

    def __init__(self, connection):
        self._connection = connection

    @property
    def sqlalchemy_connection(self):
        return self._connection

    @property
    def driver(self):
        return self._connection.connection.driver_connection

    def execute(self, statement, parameters=()):
        try:
            if isinstance(statement, str):
                bindings = tuple(parameters) if isinstance(parameters, list) else parameters
                return self._connection.exec_driver_sql(statement, bindings)
            return self._connection.execute(statement, parameters or None)
        except DBAPIError as error:
            # Existing maintenance routines handle SQLite lock and schema errors.
            raise error.orig from None

    def executemany(self, statement, parameters):
        batch = list(parameters)
        if batch:
            try:
                return self._connection.exec_driver_sql(statement, batch)
            except DBAPIError as error:
                raise error.orig from None

    def executescript(self, script):
        # Execute static schema statements without SQLite's executescript implicit commit.
        statement = ""
        for line in script.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                self.execute(statement)
                statement = ""
        if statement.strip():
            self.execute(statement)

    def commit(self):
        self._connection.commit()

    def backup(self, target):
        self.driver.backup(target.driver)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self.commit()
        else:
            self._connection.rollback()
