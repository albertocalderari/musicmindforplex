"""Durable runs, admission claims and seven-day job output."""

import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


RETENTION_SECONDS = 7 * 24 * 60 * 60
ACTIVE = ("pending", "running", "cancelling")


def require_shared_schema(db):
    if not Path(db.path).is_file():
        raise RuntimeError("The shared MusicMind database is missing")
    with db.connection() as conn:
        conn.execute("SELECT id FROM job_runs LIMIT 1")
        conn.execute("SELECT id FROM installation_settings LIMIT 1")


def init_schema(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS job_runs (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, args TEXT NOT NULL,
            trigger TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL,
            started REAL, finished REAL, exit_code INTEGER, reason TEXT,
            job_uid TEXT, pod_uid TEXT, schedule_slot TEXT, progress TEXT
        );
        CREATE INDEX IF NOT EXISTS job_runs_name_created
            ON job_runs(name, created DESC);
        CREATE INDEX IF NOT EXISTS job_runs_status
            ON job_runs(status);
        CREATE INDEX IF NOT EXISTS job_runs_schedule
            ON job_runs(name, schedule_slot, created DESC);
        CREATE TABLE IF NOT EXISTS job_claims (
            key TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES job_runs(id)
        );
        CREATE TABLE IF NOT EXISTS job_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES job_runs(id),
            created REAL NOT NULL, channel TEXT NOT NULL, stage TEXT, text TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS job_events_time ON job_events(created);
        CREATE INDEX IF NOT EXISTS job_events_run ON job_events(run_id, id);
    """)


class JobStore:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _row(cursor):
        row = cursor.fetchone()
        return None if row is None else dict(zip(cursor.keys(), row))

    def reserve(self, run_id, name, args, trigger, keys, now, schedule_slot=None):
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = self._row(conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)))
            encoded = json.dumps(args)
            if current:
                if (current["name"], current["args"], current["trigger"], current["schedule_slot"]) != (
                    name, encoded, trigger, schedule_slot
                ):
                    raise ValueError("Execution ID is already bound to a different job")
                return current
            return self._insert(conn, run_id, name, encoded, trigger, keys, now, schedule_slot)

    def reserve_scheduled(self, name, keys, now, slot, starts, ends, retry_delay, *, completed_by_start):
        with self.db.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if completed_by_start:
                completed = conn.execute("""
                    SELECT 1 FROM job_runs WHERE name = ? AND status = 'succeeded' AND (
                        schedule_slot = ? OR (trigger = 'manual' AND started >= ? AND started < ?)
                    ) LIMIT 1
                """, (name, slot, starts, ends)).fetchone()
            else:
                completed = conn.execute("""
                    SELECT 1 FROM job_runs WHERE name = ? AND status = 'succeeded'
                    AND (schedule_slot = ? OR finished >= ?) LIMIT 1
                """, (name, slot, starts)).fetchone()
            if completed:
                return None
            prior = self._row(conn.execute("""
                SELECT id, status, finished FROM job_runs WHERE name = ? AND schedule_slot = ?
                ORDER BY created DESC, rowid DESC LIMIT 1
            """, (name, slot)))
            if prior and (prior["status"] in ACTIVE or retry_delay is None
                          or now < prior["finished"] + retry_delay):
                return None
            key = f"musicmind:{name}:{slot}:{prior['id'] if prior else 'first'}"
            return self._insert(conn, uuid5(NAMESPACE_URL, key).hex, name, "[]", "scheduled", keys, now, slot)

    def _insert(self, conn, run_id, name, args, trigger, keys, now, schedule_slot):
        for key in sorted(keys):
            conflict = conn.execute("""
                SELECT job_runs.name FROM job_claims
                JOIN job_runs ON job_runs.id = job_claims.run_id
                WHERE job_claims.key = ?
            """, (key,)).fetchone()
            if conflict:
                raise ValueError(f"{conflict[0]} is running")
        conn.execute("""
            INSERT INTO job_runs(id, name, args, trigger, status, created, schedule_slot)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
        """, (run_id, name, args, trigger, now, schedule_slot))
        conn.executemany("INSERT INTO job_claims(key, run_id) VALUES (?, ?)",
                         [(key, run_id) for key in sorted(keys)])
        return self._row(conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)))

    def get(self, run_id):
        with self.db.connection() as conn:
            return self._row(conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)))

    def latest(self, name, slot=None):
        with self.db.connection() as conn:
            if slot is None:
                return self._row(conn.execute("""
                    SELECT * FROM job_runs WHERE name = ? ORDER BY created DESC, rowid DESC LIMIT 1
                """, (name,)))
            return self._row(conn.execute("""
                SELECT * FROM job_runs WHERE name = ? AND schedule_slot = ?
                ORDER BY created DESC, rowid DESC LIMIT 1
            """, (name, slot)))

    def active(self):
        with self.db.connection() as conn:
            cursor = conn.execute("""
                SELECT * FROM job_runs WHERE status IN ('pending', 'running', 'cancelling')
            """)
            columns = cursor.keys()
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def attach(self, run_id, job_uid):
        with self.db.connection() as conn:
            if conn.execute("""
                UPDATE job_runs SET job_uid = ? WHERE id = ? AND job_uid IS NULL
            """, (job_uid, run_id)).rowcount:
                return True
            return conn.execute("""
                SELECT 1 FROM job_runs WHERE id = ? AND job_uid = ?
            """, (run_id, job_uid)).fetchone() is not None

    def claim(self, run_id, pod_uid, now):
        with self.db.connection() as conn:
            return conn.execute("""
                UPDATE job_runs SET status = 'running', pod_uid = ?, started = ?
                WHERE id = ? AND status = 'pending' AND pod_uid IS NULL
            """, (pod_uid, now, run_id)).rowcount == 1

    def cancel(self, run_id):
        with self.db.connection() as conn:
            conn.execute("""
                UPDATE job_runs SET status = 'cancelling' WHERE id = ?
                AND status IN ('pending', 'running')
            """, (run_id,))

    def finish(self, run_id, status, now, exit_code, reason=None, expected=ACTIVE, *, unsubmitted=False):
        placeholders = ",".join("?" for _ in expected)
        submission_guard = "AND job_uid IS NULL AND pod_uid IS NULL" if unsubmitted else ""
        with self.db.connection() as conn:
            result = conn.execute(f"""
                UPDATE job_runs SET status = ?, finished = ?, exit_code = ?, reason = ?
                WHERE id = ? AND status IN ({placeholders})
                {submission_guard}
            """, (status, now, exit_code, reason, run_id, *expected))
            if result.rowcount:
                conn.execute("DELETE FROM job_claims WHERE run_id = ?", (run_id,))

    def progress(self, run_id, progress):
        with self.db.connection() as conn:
            conn.execute("UPDATE job_runs SET progress = ? WHERE id = ?",
                         (json.dumps(progress), run_id))

    def append(self, run_id, events, now):
        with self.db.connection() as conn:
            conn.executemany("""
                INSERT INTO job_events(run_id, created, channel, stage, text) VALUES (?, ?, ?, ?, ?)
            """, [(run_id, *event) for event in events])
            conn.execute("DELETE FROM job_events WHERE created < ?", (now - RETENTION_SECONDS,))

    def logs(self, run_id, now, *, after=None, limit=120):
        limit = min(max(int(limit), 1), 500)
        with self.db.connection() as conn:
            conn.execute("DELETE FROM job_events WHERE created < ?", (now - RETENTION_SECONDS,))
            fields = "id, created, channel, stage, text"
            if after is None:
                cursor = conn.execute(f"""
                    SELECT {fields} FROM job_events WHERE run_id = ? ORDER BY id DESC LIMIT ?
                """, (run_id, limit))
                rows = cursor.fetchall()[::-1]
            else:
                cursor = conn.execute(f"""
                    SELECT {fields} FROM job_events WHERE run_id = ? AND id > ?
                    ORDER BY id ASC LIMIT ?
                """, (run_id, after, limit))
                rows = cursor.fetchall()
            columns = cursor.keys()
            return [dict(zip(columns, row)) for row in rows]
