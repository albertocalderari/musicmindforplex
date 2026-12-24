#!/usr/bin/env python3
"""
MusicMind for Plex - AI Track Tagger
Sends track metadata to OpenAI GPT-6 Luna and stores rich genre/mood tags.
"""

import logging
import json
import time

from musicmind.clients.integrations import generate_openai_response


_log = logging.getLogger(__name__)



BATCH_SIZE = 20


def init_tags_table(conn):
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
    conn.commit()


def get_untagged_tracks(conn):
    """
    Tracks with no tags yet, ready to send to the AI tagger.

    Two things worth knowing (found July 2026, confirmed a real bug
    affecting ~19% of the library, 4,363 tracks):
    - Uses COALESCE(real_artist, artist), not raw artist. Without
      this, a "Various Artists" track that's since been resolved by
      va_resolve.py (real_artist populated) would still show the
      tagger "Various Artists" -- the resolved name lives in a
      SEPARATE column this query never looked at before.
    - Explicitly EXCLUDES tracks still artist='Various Artists' with
      real_artist NOT YET resolved. These get tagged BLIND -- the AI
      has no real artist to work with, only pattern-matches on song
      title + compilation album name (confirmed real: The Sisters of
      Mercy, a gothic rock band, got tagged "jazz, r&b, soul" purely
      because its song happened to be titled "Body and Soul" on a
      compilation called "NOW Yearbook"). Skipping these means they
      simply WAIT -- once va_resolve.py resolves them, they show up
      as untagged (assuming their bad tags get cleared, see the
      backfill note) and get tagged correctly on the next pass.
    """
    return conn.execute("""
        SELECT t.rating_key, t.title, COALESCE(t.real_artist, t.artist) as artist, t.album, t.genre
        FROM tracks t
        LEFT JOIN track_tags tt ON t.rating_key = tt.rating_key
        WHERE tt.rating_key IS NULL
          AND (t.title IS NOT NULL OR t.artist IS NOT NULL)
          AND NOT (t.artist = 'Various Artists' AND t.real_artist IS NULL)
        ORDER BY t.artist, t.album
    """).fetchall()


def build_prompt(batch):
    lines = []
    for i, (rating_key, title, artist, album, genre) in enumerate(batch, 1):
        lines.append(
            f"{i}. Artist: {artist} | Album: {album} | Track: {title} | Plex Genre: {genre or 'unknown'}"
        )

    return f"""You are a music expert. For each track below, return 4-6 specific genre, subgenre, mood, or style tags.
Be specific — avoid broad tags like "Pop" or "Rock". Prefer tags like "psychedelic soul", "bossa nova", "lo-fi hip-hop", "post-punk", "balearic", "cosmic disco", "singer-songwriter 70s", etc.

Respond ONLY with a JSON array. Each element corresponds to the track at that position (1-based).
Format: [{{"tags": ["tag1", "tag2", "tag3"]}}, ...]

Tracks:
{chr(10).join(lines)}"""


def tag_batch(conn, batch, client):
    prompt = build_prompt(batch)

    response = generate_openai_response(
        client,
        input=[{"role": "user", "content": prompt}],
    )

    raw = response.output_text.strip()

    # Strip markdown code fences if present
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]
        raw = raw.rsplit("```", 1)[0]

    results = json.loads(raw)

    for i, (rating_key, title, artist, album, genre) in enumerate(batch):
        if i >= len(results):
            break
        tags = results[i].get("tags", [])
        for tag in tags:
            tag = tag.strip().lower()
            if tag:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO track_tags (rating_key, tag, source)
                    VALUES (?, ?, 'openai')
                """,
                    (rating_key, tag),
                )
    conn.commit()


def run(conn, client):
    _log.info("MusicMind for Plex - AI Track Tagger")
    _log.info("=" * 40)

    init_tags_table(conn)

    tracks = get_untagged_tracks(conn)
    total = len(tracks)
    _log.info(f"Tracks to tag: {total}")

    if total == 0:
        _log.info("All tracks already tagged!")
        return

    tagged = 0
    batch_num = 0

    for i in range(0, total, BATCH_SIZE):
        batch = tracks[i : i + BATCH_SIZE]
        batch_num += 1

        try:
            tag_batch(conn, batch, client)
            tagged += len(batch)
            _log.info(f"  Batch {batch_num}: {tagged}/{total} tracks tagged")
            time.sleep(0.5)  # Be polite to the API
        except Exception as e:
            _log.warning("Batch %s failed (%s)", batch_num, type(e).__name__)
            time.sleep(2)
            continue

    _log.info(f"\nDone. {tagged} tracks tagged.")


def main():
    from musicmind.job_runtime import run_local

    return run_local("tagger")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
