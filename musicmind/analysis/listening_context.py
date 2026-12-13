
#!/usr/bin/env python3
"""
MusicMind for Plex - Listening Context Analysis
Builds context-aware playlists from Last.fm scrobble history:
  1. Your Afternoon  - what you play 1-5pm
  2. Weekend Flow    - what you play Saturday/Sunday
  3. Often Together  - tracks that appear in the same listening session
"""

import logging


_log = logging.getLogger(__name__)


SESSION_GAP = 1800  # 30 minutes in seconds


def init_tables(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS track_sessions (
            session_id  INTEGER,
            rating_key  TEXT,
            timestamp   INTEGER
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_sessions_rk
        ON track_sessions(rating_key)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS track_cooccurrence (
            rating_key_a  TEXT,
            rating_key_b  TEXT,
            count         INTEGER DEFAULT 1,
            PRIMARY KEY (rating_key_a, rating_key_b)
        )
    """)
    conn.commit()
    _log.info("Tables ready.\n")


def build_sessions(conn):
    _log.info("Building listening sessions...")
    conn.execute("DELETE FROM track_sessions")
    conn.execute("DELETE FROM track_cooccurrence")
    conn.commit()

    rows = conn.execute("""
        SELECT rating_key, timestamp
        FROM lastfm_scrobbles
        WHERE matched = 1
        ORDER BY timestamp ASC
    """).fetchall()

    session_id = 0
    last_ts = None
    sessions = []
    current = []

    for rating_key, ts in rows:
        if last_ts and (ts - last_ts) > SESSION_GAP:
            if current:
                sessions.append((session_id, current[:]))
            session_id += 1
            current = []
        current.append((rating_key, ts))
        last_ts = ts

    if current:
        sessions.append((session_id, current))

    _log.info(f"Found {len(sessions)} listening sessions.\n")

    # Insert into track_sessions
    for sid, tracks in sessions:
        for rk, ts in tracks:
            conn.execute(
                "INSERT INTO track_sessions (session_id, rating_key, timestamp) VALUES (?,?,?)",
                (sid, rk, ts),
            )
    conn.commit()

    # Load album lookup
    album_lookup = dict(
        conn.execute(
            "SELECT rating_key, album FROM tracks WHERE rating_key IS NOT NULL"
        ).fetchall()
    )

    # Build co-occurrence counts
    _log.info("Building co-occurrence matrix...")
    done = 0
    for sid, tracks in sessions:
        keys = list(set(rk for rk, ts in tracks))
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                # Skip same-album pairs
                if album_lookup.get(keys[i]) and album_lookup.get(
                    keys[i]
                ) == album_lookup.get(keys[j]):
                    continue
                a, b = sorted([keys[i], keys[j]])
                conn.execute(
                    """
                    INSERT INTO track_cooccurrence (rating_key_a, rating_key_b, count)
                    VALUES (?, ?, 1)
                    ON CONFLICT(rating_key_a, rating_key_b)
                    DO UPDATE SET count = count + 1
                """,
                    (a, b),
                )
        done += 1
        if done % 1000 == 0:
            conn.commit()
            _log.info(f"  {done}/{len(sessions)} sessions processed")

    conn.commit()
    total_pairs = conn.execute("SELECT COUNT(*) FROM track_cooccurrence").fetchone()[0]
    _log.info(f"Co-occurrence matrix built: {total_pairs} track pairs.\n")


def get_afternoon_tracks(conn, limit=30):
    return conn.execute(
        """
        SELECT t.rating_key, t.title, t.artist, COUNT(*) as afternoon_plays
        FROM lastfm_scrobbles s
        JOIN tracks t ON s.rating_key = t.rating_key
        WHERE CAST(strftime('%H', datetime(s.timestamp, 'unixepoch', 'localtime')) AS INTEGER) BETWEEN 13 AND 17
        GROUP BY s.rating_key
        ORDER BY afternoon_plays DESC
        LIMIT ?
    """,
        (limit,),
    ).fetchall()


def get_weekend_tracks(conn, limit=30):
    return conn.execute(
        """
        SELECT t.rating_key, t.title, t.artist, COUNT(*) as weekend_plays
        FROM lastfm_scrobbles s
        JOIN tracks t ON s.rating_key = t.rating_key
        WHERE strftime('%w', datetime(s.timestamp, 'unixepoch', 'localtime')) IN ('0', '6')
        GROUP BY s.rating_key
        ORDER BY weekend_plays DESC
        LIMIT ?
    """,
        (limit,),
    ).fetchall()


def get_often_together_tracks(conn, limit=30):
    # Find the most co-occurred pairs, then build a playlist
    # from the most connected tracks
    pairs = conn.execute("""
        SELECT rating_key_a, rating_key_b, count
        FROM track_cooccurrence
        ORDER BY count DESC
        LIMIT 200
    """).fetchall()

    # Score each track by total co-occurrence count
    scores = {}
    for a, b, count in pairs:
        scores[a] = scores.get(a, 0) + count
        scores[b] = scores.get(b, 0) + count

    top_keys = sorted(scores, key=scores.get, reverse=True)[:limit]

    results = []
    for rk in top_keys:
        row = conn.execute(
            "SELECT rating_key, title, artist FROM tracks WHERE rating_key = ?", (rk,)
        ).fetchone()
        if row:
            results.append(row)

    return results


def create_plex_playlist(plex, name, rating_keys):
    tracks = []
    for rk in rating_keys:
        try:
            tracks.append(plex.fetchItem(int(rk)))
        except Exception as e:
            _log.warning("Could not fetch track %s (%s)", rk, type(e).__name__)

    if not tracks:
        _log.info(f"  No tracks fetched for '{name}'")
        return 0

    for pl in plex.playlists():
        if pl.title == name:
            pl.delete()

    plex.createPlaylist(name, items=tracks)
    return len(tracks)


def run(conn, plex):
    _log.info("MusicMind for Plex - Listening Context Analysis")
    _log.info("=" * 50)

    init_tables(conn)
    build_sessions(conn)

    _log.info("=" * 50)
    _log.info("Generating context playlists...\n")

    # 1. Your Afternoon
    _log.info("1. Your Afternoon (1-5pm)...")
    afternoon = get_afternoon_tracks(conn)
    for row in afternoon[:5]:
        _log.info(f"   {row[3]}x  {row[2]} - {row[1]}")
    count = create_plex_playlist(plex, "🌞 Your Afternoon", [r[0] for r in afternoon])
    _log.info(f"   → Created in Plex with {count} tracks\n")

    # 2. Weekend Flow
    _log.info("2. Weekend Flow (Sat/Sun)...")
    weekend = get_weekend_tracks(conn)
    for row in weekend[:5]:
        _log.info(f"   {row[3]}x  {row[2]} - {row[1]}")
    count = create_plex_playlist(plex, "🎉 Weekend Flow", [r[0] for r in weekend])
    _log.info(f"   → Created in Plex with {count} tracks\n")

    # 3. Often Together
    _log.info("3. Often Played Together...")
    together = get_often_together_tracks(conn)
    for row in together[:5]:
        _log.info(f"   {row[2]} - {row[1]}")
    count = create_plex_playlist(plex, "🔗 Often Together", [r[0] for r in together])
    _log.info(f"   → Created in Plex with {count} tracks\n")

    _log.info("Done. Check Plexamp for your new playlists.")


def main():
    from musicmind.job_runtime import run_local

    return run_local("context")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
