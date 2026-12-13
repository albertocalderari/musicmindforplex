"""History tables shared by schema initialization and incremental imports."""


def init_plex_history(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS plex_play_events (
        server_id TEXT NOT NULL, account_id INTEGER NOT NULL, history_key TEXT NOT NULL,
        timestamp INTEGER NOT NULL, rating_key TEXT, artist TEXT, title TEXT,
        PRIMARY KEY(server_id, account_id, history_key))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_plex_play_timestamp ON plex_play_events(timestamp)")


def init_daily(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS for_you_runs (
        day TEXT PRIMARY KEY, status TEXT NOT NULL, payload TEXT NOT NULL,
        completed_at TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS for_you_listening_checks (
        server_id TEXT NOT NULL, account_id INTEGER NOT NULL, playlist_id TEXT NOT NULL,
        mix TEXT NOT NULL, skipped_day TEXT NOT NULL, played_through INTEGER NOT NULL,
        PRIMARY KEY(server_id, account_id, playlist_id))""")
