
"""Create and upgrade MusicMind's local SQLite schema."""

import logging


_log = logging.getLogger(__name__)


def init_all(conn, db_path=None):
    """Create the tables and columns shared by MusicMind workflows."""
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tracks (
            rating_key   TEXT PRIMARY KEY,
            title        TEXT,
            artist       TEXT,
            album        TEXT,
            genre        TEXT,
            year         INTEGER,
            duration_ms  INTEGER,
            play_count   INTEGER DEFAULT 0,
            last_played  TEXT,
            user_rating  REAL,
            added_at     TEXT,
            updated_at   TEXT,
            real_artist  TEXT,
            is_instrumental INTEGER,
            genres_written  INTEGER DEFAULT 0,
            rating_count INTEGER
        )
    """)
    # Columns added after the original schema — upgrade existing DBs in place
    for col, decl in [
        ("real_artist", "TEXT"),
        ("is_instrumental", "INTEGER"),
        ("genres_written", "INTEGER DEFAULT 0"),
        ("rating_count", "INTEGER"),
    ]:
        try:
            conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} {decl}")
        except Exception:
            pass  # column already exists
    # Core tables other pipeline steps depend on — ingest owns the schema
    conn.execute("""
        CREATE TABLE IF NOT EXISTS track_tags (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            rating_key  TEXT NOT NULL,
            tag         TEXT NOT NULL,
            source      TEXT DEFAULT 'openai',
            created_at  TEXT DEFAULT (datetime('now')),
            UNIQUE(rating_key, tag)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS artist_meta (
            artist        TEXT PRIMARY KEY,
            gender        TEXT,
            country       TEXT,
            era           TEXT,
            group_type    TEXT,
            active_since  INTEGER,
            mbid          TEXT,
            enriched_at   TEXT
        )
    """)
    try:
        conn.execute("ALTER TABLE artist_meta ADD COLUMN mbid TEXT")
    except Exception:
        pass  # column already exists

    # track_audio_features is also created by synapse_analyze.py, but
    # brain.py's core playlist search LEFT JOINs against it unconditionally
    # — playlist generation must work even if Synapse has never been run.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS track_audio_features (
            rating_key    TEXT PRIMARY KEY,
            bpm           REAL,
            key           TEXT,
            scale         TEXT,
            key_strength  REAL,
            danceability  REAL,
            analyzed_at   TEXT,
            bpm_reliable  INTEGER DEFAULT 1
        )
    """)
    try:
        conn.execute(
            "ALTER TABLE track_audio_features ADD COLUMN bpm_reliable INTEGER DEFAULT 1"
        )
    except Exception:
        pass  # column already exists (or table just created with it)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS synapse_errors (
            rating_key    TEXT PRIMARY KEY,
            filepath      TEXT,
            error         TEXT,
            failed_at     TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS query_log (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp         TEXT DEFAULT (datetime('now')),
            prompt            TEXT,
            tags              TEXT,
            filters           TEXT,
            buckets           TEXT,
            intent            TEXT,
            result_count      INTEGER,
            duration_ms       INTEGER,
            error             TEXT,
            openai_request    TEXT,
            openai_response   TEXT,
            prompt_tokens     INTEGER,
            completion_tokens INTEGER,
            cost_usd          REAL
        )
    """)
    try:
        conn.execute("ALTER TABLE query_log ADD COLUMN buckets TEXT")
    except Exception:
        pass  # column already exists
    try:
        conn.execute("ALTER TABLE query_log ADD COLUMN intent TEXT")
    except Exception:
        pass  # column already exists
    _init_pipeline_tables(conn)
    from musicmind.clients.database.history import init_daily, init_plex_history

    from musicmind.clients.database.jobs import init_schema as init_jobs
    from musicmind.clients.database.settings import init_settings_schema

    init_daily(conn)
    init_jobs(conn)
    init_settings_schema(conn)
    init_plex_history(conn)
    conn.commit()
    _log.info(f"Database ready: {db_path or 'MusicMind database'}\n")


def _init_pipeline_tables(conn):
    """Initialize workflow storage without importing API clients or audio models."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS lastfm_scrobbles (
            id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp INTEGER NOT NULL,
            artist TEXT, title TEXT, album TEXT, rating_key TEXT, matched INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS idx_scrobbles_timestamp ON lastfm_scrobbles(timestamp);
        CREATE INDEX IF NOT EXISTS idx_scrobbles_artist_title ON lastfm_scrobbles(artist,title);
        CREATE TABLE IF NOT EXISTS lastfm_loved (
            id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp INTEGER,
            artist TEXT, title TEXT, rating_key TEXT, matched INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS lastfm_meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS artist_gaps (
            artist TEXT PRIMARY KEY, scrobbles INTEGER, category TEXT, categorized_at TEXT);
        CREATE TABLE IF NOT EXISTS mb_unmatched_artists (
            artist TEXT PRIMARY KEY, best_score INTEGER, checked_at TEXT);
        CREATE TABLE IF NOT EXISTS track_fingerprints (
            rating_key TEXT PRIMARY KEY, fingerprint TEXT, fp_duration REAL,
            acoustid TEXT, recording_mbid TEXT, error TEXT,
            fp_at TEXT DEFAULT (datetime('now')));
        CREATE TABLE IF NOT EXISTS va_results (
            rating_key TEXT PRIMARY KEY, title TEXT, chosen_artist TEXT,
            confidence TEXT, votes_json TEXT, acoustid TEXT, recording_mbid TEXT,
            fingerprint TEXT, fp_duration REAL, error TEXT,
            analyzed_at TEXT DEFAULT (datetime('now')));
        CREATE TABLE IF NOT EXISTS vi_results (
            rating_key TEXT PRIMARY KEY, title TEXT, artist TEXT, old_tag INTEGER,
            p_inst REAL, p_voice REAL, verdict TEXT, tag_changed INTEGER,
            error TEXT, analyzed_at TEXT);
        CREATE TABLE IF NOT EXISTS track_sessions (
            session_id INTEGER, rating_key TEXT, timestamp INTEGER);
        CREATE INDEX IF NOT EXISTS idx_sessions_rk ON track_sessions(rating_key);
        CREATE TABLE IF NOT EXISTS track_cooccurrence (
            rating_key_a TEXT, rating_key_b TEXT, count INTEGER DEFAULT 1,
            PRIMARY KEY(rating_key_a,rating_key_b));
        CREATE TABLE IF NOT EXISTS genre_snapshot (
            rating_key TEXT, genre TEXT, snapped_at TEXT);
    """)
    for table, names in (
        ("artist_meta", ("mb_country_checked_at",)),
        ("track_fingerprints", ("mbid_check_status", "mbid_checked_at")),
    ):
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name in names:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT")
