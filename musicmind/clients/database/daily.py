"""Daily decisions are durable independently of worker log retention."""

import json
from datetime import datetime
from sqlalchemy import text

from musicmind.clients.database import Database
from musicmind.clients.database.history import init_daily


class DailyStore:
    def __init__(self, db: Database):
        self.db = db

    def last_completed_at(self) -> datetime | None:
        with self.db.connection() as conn:
            value = conn.execute(text("""
                SELECT MAX(completed_at) FROM for_you_runs WHERE status = :status
            """), {"status": "completed"}).scalar()
        return datetime.fromisoformat(value) if value else None

    def load(self, day):
        with self.db.connection() as conn:
            init_daily(conn)
            row = conn.execute("SELECT status,payload FROM for_you_runs WHERE day=?", (day,)).fetchone()
        if row:
            return row[0], json.loads(row[1])
        return "", {}

    def publication(self, keys):
        with self.db.connection() as conn:
            row = conn.execute("""SELECT completed_at,payload FROM for_you_runs
                WHERE status='completed' AND completed_at IS NOT NULL
                ORDER BY day DESC LIMIT 1""").fetchone()
        if row and keys == {str(t["rating_key"]) for t in json.loads(row[1])["tracks"]}:
            return datetime.fromisoformat(row[0])

    def last_skip(self, identity, mix):
        with self.db.connection() as conn:
            return conn.execute("""SELECT skipped_day, played_through FROM for_you_listening_checks
                WHERE server_id=? AND account_id=? AND playlist_id=? AND mix=?""",
                (*identity, mix)).fetchone()

    def skip(self, identity, mix, day, played_through):
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO for_you_listening_checks
                (server_id,account_id,playlist_id,mix,skipped_day,played_through)
                VALUES (?,?,?,?,?,?) ON CONFLICT(server_id,account_id,playlist_id)
                DO UPDATE SET mix=excluded.mix, skipped_day=excluded.skipped_day,
                played_through=excluded.played_through""", (*identity, mix, day, played_through))

    def pending(self, day, payload):
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO for_you_runs(day,status,payload) VALUES (?,'pending',?)
                ON CONFLICT(day) DO UPDATE SET status='pending', payload=excluded.payload, completed_at=NULL""",
                (day, json.dumps(payload)))

    def complete(self, day, completed_at):
        with self.db.connection() as conn:
            conn.execute("UPDATE for_you_runs SET status='completed',completed_at=? WHERE day=?",
                         (completed_at.isoformat(), day))

    def replace_completed(self, day, payload, completed_at):
        with self.db.connection() as conn:
            init_daily(conn)
            conn.execute("""INSERT INTO for_you_runs(day,status,payload,completed_at)
                VALUES (?,'completed',?,?) ON CONFLICT(day) DO UPDATE SET
                status=excluded.status, payload=excluded.payload, completed_at=excluded.completed_at""",
                (day, json.dumps(payload), completed_at.isoformat()))
