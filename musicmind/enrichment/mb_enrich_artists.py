#!/usr/bin/env python3
"""
MusicMind for Plex - MusicBrainz Artist Enrichment

Looks up each unenriched artist against the MusicBrainz API to get
accurate country, gender, and era data (replacing OpenAI guesses with
real recorded data where available). Artists MusicBrainz can't
confidently match are logged to mb_unmatched_artists for the OpenAI
fallback (enrich_artists.py) to handle.

No API key required — MusicBrainz only requires a descriptive
User-Agent and a max of 1 request/second.
"""

import logging
import sys

import time
import urllib.request
import urllib.parse
import urllib.error
import json
from datetime import datetime


_log = logging.getLogger(__name__)


MB_BASE = "https://musicbrainz.org/ws/2"
USER_AGENT = "MusicMindForPlex/1.0 (https://github.com/earthmonkey419/musicmindforplex)"
CONFIDENCE_THRESHOLD = 85
REQUEST_DELAY = 1.1  # seconds, slightly over the 1 req/sec limit for safety


def init_tables(conn):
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
        pass  # column already exists (or table just created with it)
    try:
        # Stamped when a MusicBrainz lookup has confirmed whether the artist
        # has a country; used by the "every mbid has country" integrity check.
        conn.execute("ALTER TABLE artist_meta ADD COLUMN mb_country_checked_at TEXT")
    except Exception:
        pass  # column already exists
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mb_unmatched_artists (
            artist        TEXT PRIMARY KEY,
            best_score    INTEGER,
            checked_at    TEXT
        )
    """)
    conn.commit()


# Placeholder/non-artist strings that should never be sent to MusicBrainz —
# loose-query fuzzy matching can otherwise match these to unrelated real
# artists with high confidence, corrupting artist_meta with a wrong mbid.
PLACEHOLDER_ARTISTS = ("Various Artists", "VA", "Unknown Artist", "Unknown")


def get_unenriched_artists(conn):
    """
    Returns artists still needing MusicBrainz lookup — either brand-new
    artists with no artist_meta row at all, or existing artists (e.g.
    from earlier OpenAI-only enrichment) that don't yet have an mbid.
    Skips anything already logged as unmatched, and skips known
    placeholder/non-artist strings entirely.
    """
    placeholders = ",".join("?" for _ in PLACEHOLDER_ARTISTS)
    return [
        row[0]
        for row in conn.execute(
            f"""
        SELECT DISTINCT COALESCE(t.real_artist, t.artist) as effective_artist
        FROM tracks t
        LEFT JOIN artist_meta am ON am.artist = COALESCE(t.real_artist, t.artist)
        WHERE COALESCE(t.real_artist, t.artist) IS NOT NULL
          AND COALESCE(t.real_artist, t.artist) != ''
          AND (am.artist IS NULL OR am.mbid IS NULL)
          AND COALESCE(t.real_artist, t.artist) NOT IN (SELECT artist FROM mb_unmatched_artists)
          AND COALESCE(t.real_artist, t.artist) NOT IN ({placeholders})
        ORDER BY effective_artist
    """,
            PLACEHOLDER_ARTISTS,
        ).fetchall()
    ]


class MBRequestError(Exception):
    """Raised when a MusicBrainz request fails after all retries -- this
    means the request itself broke (network/503/timeout), NOT that
    MusicBrainz has no match. Callers must not treat this the same as a
    genuine no-match result (see enrich())."""

    pass


MAX_RETRIES = 5
RETRY_BACKOFF = 5  # seconds, multiplied by attempt number; capped below
MAX_RETRY_BACKOFF = 60


def _retry_delay(error, attempt):
    """Return a polite delay, honoring a server-provided Retry-After."""
    if isinstance(error, urllib.error.HTTPError):
        retry_after = error.headers.get("Retry-After") if error.headers else None
        if retry_after:
            try:
                return min(MAX_RETRY_BACKOFF, max(1, int(retry_after)))
            except ValueError:
                # HTTP-date form is uncommon; fall back to exponential backoff.
                pass
    return min(MAX_RETRY_BACKOFF, RETRY_BACKOFF * (2 ** (attempt - 1)))


def mb_request(url):
    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            last_error = e
            if attempt < MAX_RETRIES:
                time.sleep(_retry_delay(e, attempt))
    raise MBRequestError(str(last_error))


# MusicBrainz's own "Various Artists" catch-all entity — a stable, permanent
# MBID. This entity has dozens of multilingual aliases and can match almost
# any obscure/ambiguous query with a misleadingly high relevance score. It
# should never be accepted as a real artist match, regardless of score.
MB_VARIOUS_ARTISTS_ID = "89ad4ac3-39f7-470e-963a-56509c546377"


def search_artist(name):
    """Search MusicBrainz for an artist name. Returns best match dict or None.
    Raises MBRequestError if the request failed after retries -- this must
    NOT be treated as "no match found" by the caller."""
    query = urllib.parse.quote(name)
    url = f"{MB_BASE}/artist?query={query}&fmt=json&limit=5"
    data = mb_request(url)

    artists = data.get("artists", [])
    # Exclude MusicBrainz's "Various Artists" catch-all — never a real match
    artists = [a for a in artists if a.get("id") != MB_VARIOUS_ARTISTS_ID]
    if not artists:
        return None

    best = max(artists, key=lambda a: a.get("score", 0))
    return best


def lookup_artist(mbid):
    """Fetch full artist details by MBID. Returns dict.
    Raises MBRequestError if the request failed after retries."""
    url = f"{MB_BASE}/artist/{mbid}?fmt=json"
    return mb_request(url)


def year_to_era(year):
    """Convert a year like 1978 to a decade string like '70s'."""
    if not year:
        return None
    try:
        y = int(str(year)[:4])
    except (ValueError, TypeError):
        return None
    decade = (y % 100) // 10 * 10
    return f"{decade}s"


def enrich(conn, test_mode=False, limit=None):
    init_tables(conn)
    artists = get_unenriched_artists(conn)
    total = len(artists)

    if test_mode:
        artists = artists[: limit or 10]
        total = len(artists)
        _log.info("=" * 40)
        _log.info("DRY RUN — nothing will be written to the database")
        _log.info("=" * 40)
    elif limit:
        artists = artists[:limit]
        total = len(artists)
        _log.info(f"LIMITED RUN — processing only {total} artists\n")

    _log.info(f"MusicMind for Plex - MusicBrainz Artist Enrichment")
    _log.info("=" * 40)
    _log.info(f"Found {total} {'test ' if test_mode else ''}artists to check.\n")

    matched = 0
    unmatched = 0
    failed = 0

    for i, artist in enumerate(artists, 1):
        try:
            result = search_artist(artist)
        except MBRequestError as e:
            failed += 1
            _log.info(
                f"  \u26a0\ufe0f Search request failed for '{artist}' after retries ({e}) -- will retry next run, not marked unmatched"
            )
            time.sleep(REQUEST_DELAY)
            continue
        time.sleep(REQUEST_DELAY)

        score = result.get("score", 0) if result else 0

        if not result or score < CONFIDENCE_THRESHOLD:
            unmatched += 1
            if test_mode:
                _log.info(f"  ⚠️ WOULD SKIP (low confidence): {artist} (score: {score})")
            else:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO mb_unmatched_artists (artist, best_score, checked_at)
                    VALUES (?, ?, ?)
                """,
                    (artist, score, datetime.now().isoformat()),
                )
                conn.commit()
                _log.info(f"  ⚠️ SKIPPED (low confidence): {artist} (score: {score})")
            continue

        mbid = result.get("id")
        try:
            details = lookup_artist(mbid)
        except MBRequestError as e:
            failed += 1
            _log.info(
                f"  \u26a0\ufe0f Lookup request failed for {mbid} after retries ({e}) -- will retry next run, not marked unmatched"
            )
            time.sleep(REQUEST_DELAY)
            continue
        time.sleep(REQUEST_DELAY)

        if not details:
            unmatched += 1
            if test_mode:
                _log.info(f"  ⚠️ WOULD SKIP (lookup failed): {artist}")
            else:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO mb_unmatched_artists (artist, best_score, checked_at)
                    VALUES (?, ?, ?)
                """,
                    (artist, score, datetime.now().isoformat()),
                )
                conn.commit()
            continue

        country = None
        area = details.get("area")
        if area:
            country = area.get("name")

        gender = details.get("gender")  # only present for type: Person
        if gender:
            # MusicBrainz's API returns "Male"/"Female" capitalized —
            # normalize to lowercase to match the convention used
            # elsewhere in artist_meta (the OpenAI fallback writes
            # lowercase 'male'/'female'). Without this, gender was
            # effectively split into two separate, uncombined
            # categories in the stats charts.
            gender = gender.lower()
        # Note: era intentionally NOT set here — MusicBrainz has no reliable
        # "primary decade of activity" field. Era is left to the OpenAI
        # fallback (enrich_artists.py), which is better suited to that
        # interpretive judgment than raw MusicBrainz data.

        matched += 1

        if test_mode:
            _log.info(f"  ✅ WOULD MATCH: {artist}")
            _log.info(f"       mbid:    {mbid}")
            _log.info(f"       score:   {score}")
            _log.info(f"       country: {country}")
            _log.info(f"       gender:  {gender}")
        else:
            now = datetime.now().isoformat()
            conn.execute(
                """
                INSERT OR REPLACE INTO artist_meta
                    (artist, gender, country, mbid, enriched_at, mb_country_checked_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (artist, gender, country, mbid, now, now),
            )
            conn.commit()

            if i % 25 == 0:
                _log.info(
                    f"  {i}/{total} checked... ({matched} matched, {unmatched} unmatched)"
                )

    if test_mode:
        _log.info("\n" + "=" * 40)
        _log.info(
            f"DRY RUN COMPLETE — {matched} would match, {unmatched} would be unmatched"
        )
        _log.info("Nothing was written to the database.")
        _log.info("=" * 40)
    else:
        _log.info(
            f"\nDone. {matched} artists enriched via MusicBrainz, {unmatched} unmatched (fallback to AI)."
        )


def run(conn, *, test_mode=False, limit=None):
    conn.execute("PRAGMA busy_timeout=60000")
    enrich(conn, test_mode=test_mode, limit=limit)


def main():
    from musicmind.job_runtime import run_local

    return run_local("mbenrich", argv=sys.argv[1:])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
