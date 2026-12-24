"""Playlist, collection and diagnostics operations shared by Reflex and HTTP."""

from datetime import datetime
import re
import sqlite3

from musicmind.application.jobs import Jobs
from musicmind.application.playlist import PLAYLIST_ORDERS, PlaylistEngine, detect_instrumental_intent, search_tracks, sequence_for_flow
from musicmind.clients.database import Database
from musicmind.clients.database.console import query_catalogue
from musicmind.clients.database.daily import DailyStore
from musicmind.clients.integrations import PlexClient, playlist_editable
from musicmind.application.itunes import import_library, sync_ratings_to_plex
from musicmind.models.errors import IntegrationUnavailable, InvalidInput, NotFound, PlaylistScanFailed


def _table_has_column(conn, table, column):
    return column in [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]



def _integrity_assertions(has_marker):
    """
    Data Integrity Checks for the /tests page. Every entry is read-only SQL.
      query      COUNT(*) of failing rows; 0 means PASS
      why        what the invariant protects
      breakdown  optional SQL returning (bucket, n); shown on FAIL
      sample     optional SQL returning up to 25 offending rows; shown on FAIL
      fix        how to repair. Display only.
    has_marker: whether artist_meta.mb_country_checked_at exists yet. Until
    it does, check 1 runs in its original form.
    """
    if has_marker:
        c1_where = (
            "mbid IS NOT NULL AND country IS NULL AND mb_country_checked_at IS NULL"
        )
        c1_fix = (
            "Back up first:\n"
            "  cp musicmind.db musicmind.pre-country-fill.db\n\n"
            "Preview a few lookups (no writes):\n"
            "  python3.12 mb_fill_country.py --test --limit 5\n\n"
            "Then run it for real (about 1.1 seconds per MBID):\n"
            "  python3.12 mb_fill_country.py\n\n"
            "It writes a country only where MusicBrainz records one, and stamps every\n"
            "MBID it successfully looks up. Artists MusicBrainz has no area for stop\n"
            "failing this check. Rows that still fail afterwards had a failed request;\n"
            "run the script again to retry them."
        )
    else:
        c1_where = "mbid IS NOT NULL AND country IS NULL"
        c1_fix = (
            "This check is still in its original form because the column\n"
            "artist_meta.mb_country_checked_at does not exist yet.\n\n"
            "Back up first:\n"
            "  cp musicmind.db musicmind.pre-country-fill.db\n\n"
            "Preview a few lookups (no writes):\n"
            "  python3.12 mb_fill_country.py --test --limit 5\n\n"
            "The first real run adds the column, fills countries where MusicBrainz\n"
            "has one, and stamps the rest as checked:\n"
            "  python3.12 mb_fill_country.py"
        )

    return {
        "mbid_has_country": {
            "label": "Every artist with an mbid also has country set",
            "query": f"SELECT COUNT(*) FROM artist_meta WHERE {c1_where}",
            "expect_zero": True,
            "why": (
                "Country filters and the country charts skip artists with a blank "
                "country. An artist with an MBID should either have a country or "
                "have been checked against MusicBrainz and confirmed to have none "
                "recorded (many small or obscure artists have no area on MusicBrainz)."
            ),
            "breakdown": f"""
                SELECT CASE
                         WHEN mbid IN (SELECT mbid FROM artist_meta
                                       WHERE mbid IS NOT NULL
                                       GROUP BY mbid HAVING COUNT(*) > 1)
                           THEN 'MBID shared with other rows (collab credits / name variants)'
                         ELSE 'Own MBID'
                       END AS bucket,
                       COUNT(*) AS n
                FROM artist_meta
                WHERE {c1_where}
                GROUP BY bucket
                ORDER BY n DESC
            """,
            "sample": f"""
                SELECT artist, mbid, group_type, enriched_at
                FROM artist_meta
                WHERE {c1_where}
                ORDER BY artist
                LIMIT 25
            """,
            "fix": c1_fix,
        },
        "no_null_era": {
            "label": "No artist has a NULL era value",
            "query": "SELECT COUNT(*) FROM artist_meta WHERE era IS NULL",
            "expect_zero": True,
            "why": (
                "Decade filters and era charts exclude artists with no era. "
                "MusicBrainz cannot supply an era, so the AI enrichment step fills "
                "it for every artist, including ones MusicBrainz already matched."
            ),
            "breakdown": """
                SELECT CASE WHEN mbid IS NULL
                            THEN 'No MBID (not yet enriched at all)'
                            ELSE 'Has MBID (matched by MusicBrainz, AI era pass pending)'
                       END AS bucket,
                       COUNT(*) AS n
                FROM artist_meta
                WHERE era IS NULL
                GROUP BY bucket
                ORDER BY n DESC
            """,
            "sample": """
                SELECT artist, mbid, group_type, enriched_at
                FROM artist_meta
                WHERE era IS NULL
                ORDER BY artist
                LIMIT 25
            """,
            "fix": (
                "Run the AI enrichment step; it picks up every artist whose era is NULL.\n"
                "Small trial first:\n"
                "  python3.12 -m musicmind.enrichment.enrich_artists --limit 5\n\n"
                "Then the full run (or use the AI enrich step in Back Office):\n"
                "  python3.12 -m musicmind.enrichment.enrich_artists"
            ),
        },
        "unmatched_artists_not_in_meta": {
            "label": "No artist appears in both artist_meta and mb_unmatched_artists",
            "query": """
                SELECT COUNT(*) FROM mb_unmatched_artists u
                JOIN artist_meta m ON m.artist = u.artist
                WHERE m.mbid IS NOT NULL
            """,
            "expect_zero": True,
            "why": (
                "mb_unmatched_artists is the list of artists MusicBrainz enrichment "
                "skips. An artist that is on it but also has an MBID means the log is "
                "stale: it was matched some other way after being logged. Lookups are "
                "unaffected, but the two tables disagree about what is matched."
            ),
            "breakdown": """
                SELECT CASE
                         WHEN u.best_score IS NULL THEN 'Logged by hand (no score)'
                         WHEN u.best_score = 0     THEN 'Score 0 (failed search or no result)'
                         WHEN u.best_score >= 85   THEN 'Score 85+ (should have matched)'
                         ELSE 'Score below 85'
                       END AS bucket,
                       COUNT(*) AS n
                FROM mb_unmatched_artists u
                JOIN artist_meta m ON m.artist = u.artist
                WHERE m.mbid IS NOT NULL
                GROUP BY bucket
                ORDER BY n DESC
            """,
            "sample": """
                SELECT m.artist, m.mbid, u.best_score, u.checked_at
                FROM mb_unmatched_artists u
                JOIN artist_meta m ON m.artist = u.artist
                WHERE m.mbid IS NOT NULL
                ORDER BY u.checked_at
                LIMIT 25
            """,
            "fix": (
                "The unmatched log is only a skip list, so entries for artists that now\n"
                "have an MBID can be removed. Back up first:\n"
                "  cp musicmind.db musicmind.pre-unmatched-cleanup.db\n\n"
                "Then:\n"
                '  sqlite3 musicmind.db "DELETE FROM mb_unmatched_artists\n'
                '    WHERE artist IN (SELECT artist FROM artist_meta WHERE mbid IS NOT NULL);"'
            ),
        },
    }




class Application:
    def __init__(self, db: Database, plex: PlexClient, engine: PlaylistEngine,
                 jobs: Jobs):
        self.db = db
        self.plex = plex
        self.engine = engine
        self.jobs = jobs

    def create(self, data: dict) -> dict:
        name = data.get("name", "").strip()
        rating_keys = data.get("rating_keys", [])
        prompt = data.get("prompt", "").strip() or None
        if not name:
            raise InvalidInput("No playlist name provided")
        if name.casefold() == "for you":
            raise InvalidInput("The For You playlist is managed by the daily job. Choose another name.")
        if not rating_keys:
            raise InvalidInput("No tracks provided")
        published = self.plex.publish_playlist(name, rating_keys, prompt)
        result = {"success": True, "count": published.count, "name": name, "key": published.key}
        if published.warning:
            result["warning"] = published.warning
        return result

    def playlists(self) -> dict:
        return self.plex.list_playlists()

    def open_track_audio(self, key: int, byte_range: str):
        return self.plex.open_track_audio(key, byte_range)

    def for_you_last_refreshed(self) -> str:
        completed = DailyStore(self.db).last_completed_at()
        return f"{completed.day} {completed:%b %Y}" if completed else ""

    def scan(self) -> dict:
        try:
            self.plex.scan()
        except IntegrationUnavailable:
            raise
        except Exception as exc:
            raise PlaylistScanFailed("Plex could not start the library scan.") from exc
        return {"success": True, "message": "Library scan triggered in Plex."}

    def home_stats(self) -> dict:
        totals = {"tracks": 0, "artists": 0, "plays": 0}
        with self.db.connection(timeout=10) as conn:
            try:
                totals["tracks"] = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
                totals["artists"] = conn.execute(
                    "SELECT COUNT(DISTINCT COALESCE(real_artist, artist)) FROM tracks "
                    "WHERE artist IS NOT NULL AND artist != ''"
                ).fetchone()[0]
                totals["plays"] = conn.execute("SELECT COUNT(*) FROM lastfm_scrobbles").fetchone()[0]
            except sqlite3.Error:
                pass  # A fresh installation may not have library tables yet.
        return totals

    def query_logs(self) -> list[dict]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT timestamp, prompt, result_count, duration_ms, error, cost_usd "
                "FROM query_log ORDER BY id DESC LIMIT 100"
            ).fetchall()
        return [
            {"timestamp": row[0] or "", "prompt": row[1] or "", "count": row[2] or 0,
             "duration": row[3] or 0, "error": row[4] or "", "cost": row[5] or 0}
            for row in rows
        ]

    def gaps(self) -> list[dict]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT category, artist, scrobbles FROM artist_gaps ORDER BY scrobbles DESC"
            ).fetchall()
        return [{"category": category, "artist": artist, "scrobbles": scrobbles}
                for category, artist, scrobbles in rows]

    def import_itunes(self, data: bytes) -> dict:
        return import_library(data, self.db)

    def sync_ratings(self) -> dict:
        return sync_ratings_to_plex(self.db, self.plex.server(self.plex.settings()))

    def query(self, data: dict) -> dict:
        return query_catalogue(self.db, data.get("sql", ""), data.get("limit"))

    def run_assertion(self, assertion_id: str) -> dict:
        with self.db.connection() as conn:
            conn.execute("PRAGMA query_only = ON")
            has_marker = _table_has_column(conn, "artist_meta", "mb_country_checked_at")
            assertions = _integrity_assertions(has_marker)
            if assertion_id not in assertions:
                raise NotFound("Unknown assertion")
            assertion = assertions[assertion_id]
            count = conn.execute(assertion["query"]).fetchone()[0]
            passed = count == 0 if assertion["expect_zero"] else count > 0
            payload = {"label": assertion["label"], "pass": passed, "count": count,
                       "why": assertion.get("why", "")}
            if not passed:
                payload["fix"] = assertion.get("fix", "")
                if assertion.get("breakdown"):
                    payload["breakdown"] = [
                        {"label": str(label), "n": total}
                        for label, total in conn.execute(assertion["breakdown"])
                    ]
                if assertion.get("sample"):
                    cursor = conn.execute(assertion["sample"])
                    payload["sample"] = {
                        "columns": list(cursor.keys()),
                        "rows": [["" if value is None else str(value) for value in row] for row in cursor],
                    }
        return payload

    def preview(self, data: dict):
        order = data.get("order") or "BPM flow"
        if order not in PLAYLIST_ORDERS:
            raise InvalidInput("Unknown playlist order")
        prompt = data.get("prompt", "").strip()
        bucket_names = (
            data.get("buckets") or None
        )  # optional list of genre bucket names to narrow tag vocabulary
        strict_buckets = bool(
            bucket_names
        )  # confirmed default (July 2026): checking ANY bucket means strict genre-only vocabulary — proven 3/3 on production that this produces genuinely genre-coherent results, and lets the AI interpret the prompt's mood THROUGH the selected genre's own vocabulary rather than reaching for generic cross-genre mood words

        tags = []
        intent = "mood"
        search_term = None
        detected_filters = {}
        classification = {}
        lastfm_rating_keys = None
        query_log_id = None

        # Explicit lastfm: prefix — bypasses normal mood/AI classification
        # and uses the dedicated date parser.
        if prompt.lower().startswith("lastfm:"):
            date_text = prompt[len("lastfm:") :].strip()
            dates = self.engine.extract_lastfm_dates(date_text)
            lastfm_rating_keys = self.engine.get_scrobbled_tracks_in_range(
                dates["start_date"], dates["end_date"]
            )
            intent = "lastfm_range"
            search_term = f"{dates['start_date']} to {dates['end_date']}"
            query_log_id = self.engine.log_query(prompt=prompt, intent=intent)
        elif prompt:
            # Centralized logging (July 2026): self.engine.classify_prompt() now
            # logs itself immediately on return — this is the ONE call
            # that runs for nearly every real prompt regardless of
            # eventual intent, closing the gap where title_search/
            # artist_search/filter_only prompts were never logged at
            # all (confirmed via two real examples: "Dance Dance",
            # "I love humanity"). self.engine.expand_prompt() below, when it also
            # runs, appends onto this SAME row instead of creating a
            # duplicate — true combined cost across both API calls.
            classification, query_log_id = self.engine.classify_prompt(prompt)
            intent = classification.get("intent", "mood")
            search_term = classification.get("title_search") or classification.get(
                "artist_search"
            )
            detected_filters = classification.get("filters", {}) or {}

            # Expand mood if there is a mood component
            mood = classification.get("mood")
            if mood and intent in ("mood", "filter_only"):
                if intent == "mood":
                    tags, query_log_id = self.engine.expand_prompt(
                        prompt, bucket_names, strict=strict_buckets, log_id=query_log_id
                    )
                # for filter_only with no mood, skip expansion

        filters = {
            "unplayed": data.get("unplayed", False),
            # Fallback to the AI-detected genre (classify_prompt's
            # own GENRE field) when the manual dropdown wasn't used.
            # Confirmed real bug (query_log ids 122/127/129/197):
            # genre-only prompts like "samba rock" got mood: null
            # (correctly -- it's not a mood), which skipped
            # self.engine.expand_prompt() entirely, AND the AI's correctly-
            # detected genre was being silently discarded here.
            # Manual dropdown still wins if the user explicitly set one.
            "genre": data.get("genre") or classification.get("genre") or None,
            "min_year": int(data["min_year"]) if data.get("min_year") else None,
            "max_year": int(data["max_year"]) if data.get("max_year") else None,
            "min_plays": int(data["min_plays"])
            if data.get("min_plays")
            else detected_filters.get("min_plays"),
            "popularity_min": int(data["popularity_min"])
            if data.get("popularity_min")
            else detected_filters.get("popularity_min"),
            "max_plays": int(data["max_plays"]) if data.get("max_plays") else None,
            "limit": int(data.get("limit", 30)),
            "max_per_artist": int(data.get("max_per_artist", 3)),
            "min_rating": float(data["min_rating"]) if data.get("min_rating") else None,
            "gender": data.get("gender") or detected_filters.get("gender") or None,
            "country": data.get("country") or detected_filters.get("country") or None,
            "era": data.get("era") or detected_filters.get("era") or None,
            "instrumental": 1
            if data.get("instrumental")
            else (detect_instrumental_intent(prompt) if prompt else None),
            "vocal_tolerance": float(data["vocal_tolerance"])
            if data.get("vocal_tolerance")
            else None,
            "bpm_min": int(data["bpm_min"]) if data.get("bpm_min") else None,
            "bpm_max": int(data["bpm_max"]) if data.get("bpm_max") else None,
            "danceability": data.get("danceability") or None,
            "order": order,
            "bucket_names": bucket_names,
            "lastfm_rating_keys": lastfm_rating_keys,
            "title_search": classification.get("title_search"),
            "artist_search": classification.get("artist_search"),
            "year_search": detected_filters.get("year")
            or (search_term if intent == "year_search" else None),
            "intent": intent,
        }

        # Found real (July 2026): the "Tracks per artist" field
        # defaults to 1 in the UI and is always sent explicitly, which
        # correctly serves its real purpose -- variety across many
        # different artists in a mood/vibe result set -- but makes no
        # sense once the search has already been narrowed to a single
        # named artist. Confirmed real: "Popular tracks by David
        # Bowie" was silently capped to one track even though 30 real
        # matches existed. For artist_search specifically, the user's
        # actual limit control is the `limit` field itself; ignore
        # whatever max_per_artist the client sent and use a high
        # enough value that it's effectively uncapped.
        if intent == "artist_search":
            filters["max_per_artist"] = max(filters["limit"], 100)

        tracks = search_tracks(self.db, tags, filters)
        self.engine.update_query_log_result_count(query_log_id, len(tracks), filters)

        tracks = sequence_for_flow(tracks, order)

        response = {
            "tags": tags,
            "tracks": tracks,
            "intent": intent,
            "search_term": search_term,
            "detected_filters": detected_filters,
            "dj_ified": order == "BPM flow",
            "playlist_order": order,
        }

        # Found via July 2026 fresh-install sanity check: checking
        # "Instrumental only" on an install with no VI data at all
        # (fresh v3-dev, model never downloaded) silently returned
        # zero results with no explanation. Distinguish that from
        # "genuinely nothing matches this specific query."
        if (
            filters.get("instrumental") == 1
            and len(tracks) == 0
            and self.engine.no_instrumental_data_exists()
        ):
            response["warning"] = (
                "No tracks have been analyzed for voice/instrumental content "
                "yet. Run VI verification from the Admin page (requires "
                "downloading the voice/instrumental model first — see the "
                "Admin page for the download link)."
            )

        return response


    def onthisday(self, data: dict):
        """
        Zero-AI-cost complement to the typed lastfm: prefix. User picks a
        single date via a UI date picker; returns tracks scrobbled within
        an 8-day window centered on it (get_scrobbled_tracks_around_date
        already handles the window math). No OpenAI call involved at all —
        entirely deterministic, since the input is already an unambiguous
        ISO date, not natural language needing interpretation.
        """
        order = data.get("order") or "BPM flow"
        if order not in PLAYLIST_ORDERS:
            raise InvalidInput("Unknown playlist order")
        target_date = data.get("date", "").strip()
        if not target_date:
            raise InvalidInput("No date provided")

        try:
            rating_keys = self.engine.get_scrobbled_tracks_around_date(target_date, window_days=4)
            missing = self.engine.get_missing_scrobbles_around_date(target_date, window_days=4)
        except ValueError:
            raise InvalidInput("Invalid date format")

        filters = {
            **{
                "limit": int(data.get("limit", 30)),
                "max_per_artist": int(data.get("max_per_artist", 1)),
            },
            "lastfm_rating_keys": rating_keys,
        }

        tracks = search_tracks(self.db, [], filters)

        tracks = sequence_for_flow(tracks, order)

        return (
            {
                "tracks": tracks,
                "missing": missing,  # real Last.fm scrobbles from this window that never matched a local track -- shown separately, never included in the playlist
                "intent": "lastfm_window",
                "search_term": f"{target_date} ± 4 days",
            }
        )


    def based_on_search(self, q: str = ""):
        """Autocomplete for the 'Based on:' box -- searches both track
        titles and artist names, clearly labeled by type, so the frontend
        knows which mode to use once the user picks a suggestion."""
        q = q.strip()
        if len(q) < 2:
            return {"results": []}

        with self.db.connection() as conn:
            track_rows = conn.execute(
                """
                SELECT rating_key, title, COALESCE(real_artist, artist) as artist
                FROM tracks WHERE title LIKE ? LIMIT 8
            """,
                (f"%{q}%",),
            ).fetchall()
            artist_rows = conn.execute(
                """
                SELECT DISTINCT COALESCE(real_artist, artist) as artist
                FROM tracks WHERE COALESCE(real_artist, artist) LIKE ? LIMIT 8
            """,
                (f"%{q}%",),
            ).fetchall()

        results = [
            {"type": "track", "rating_key": rk, "label": f"{title} — {artist}"}
            for rk, title, artist in track_rows
        ]
        results += [
            {"type": "artist", "value": a[0], "label": f"{a[0]} (artist)"}
            for a in artist_rows
        ]
        return {"results": results}


    def based_on(self, data: dict):
        """The actual 'Based on:' results -- routes to track mode (local
        tag+Synapse blend, no AI) or artist mode (Last.fm real similarity
        data, AI only as a last-resort fallback) depending on what the
        user picked."""
        order = data.get("order") or "BPM flow"
        if order not in PLAYLIST_ORDERS:
            raise InvalidInput("Unknown playlist order")
        seed_type = data.get("type")
        limit = int(data.get("limit", 30))
        max_per_artist = int(data.get("max_per_artist", 3))

        if seed_type == "track":
            rating_key = data.get("rating_key")
            if not rating_key:
                raise InvalidInput("No track specified")
            results = self.engine.find_similar_by_track(
                rating_key, limit=limit, max_per_artist=max_per_artist
            )
            # Found missing entirely (July 2026): the /based-on routes
            # were built after centralized logging and never wired
            # into it -- same class of gap as the original
            # title_search/artist_search issue, just for a brand new
            # code path. self.engine.log_query() works standalone (no
            # classify_prompt needed), same pattern already used for
            # the lastfm: prefix path.
            log_id = self.engine.log_query(
                prompt=f"[based-on:track] {data.get('seed_label', rating_key)}",
                intent="based_on_track",
            )
            self.engine.update_query_log_result_count(
                log_id, len(results), {"limit": limit, "max_per_artist": max_per_artist, "order": order}
            )
            return {"tracks": sequence_for_flow(results, order), "mode": "track"}
        elif seed_type == "artist":
            artist = data.get("value")
            if not artist:
                raise InvalidInput("No artist specified")
            results, source = self.engine.find_similar_by_artist(
                artist, limit=limit, max_per_artist=max_per_artist
            )
            log_id = self.engine.log_query(
                prompt=f"[based-on:artist] {artist}", intent="based_on_artist"
            )
            self.engine.update_query_log_result_count(
                log_id,
                len(results),
                {"limit": limit, "max_per_artist": max_per_artist, "source": source, "order": order},
            )
            return {"tracks": sequence_for_flow(results, order), "mode": "artist", "source": source}
        else:
            raise InvalidInput("Unknown seed type")

    def stats_data(self, genre_limit: int = 10, artist_limit: int = 10, country_limit: int = 10):
        with self.db.connection() as conn:
            # Tile row-count limits — configurable per-tile from the Stats page
            # (persisted client-side in localStorage, not the database, so a
            # future code sync can never silently revert someone's preference).

            listening_by_year = conn.execute(
                "SELECT strftime('%Y', datetime(timestamp, 'unixepoch', 'localtime')) as year, COUNT(*) as plays FROM lastfm_scrobbles GROUP BY year ORDER BY year"
            ).fetchall()
            listening_by_month = conn.execute(
                "SELECT strftime('%Y-%m', datetime(timestamp, 'unixepoch', 'localtime')) as month, COUNT(*) as plays FROM lastfm_scrobbles GROUP BY month ORDER BY month"
            ).fetchall()
            from musicmind.application.itunes import listening_history
            itunes_listening = listening_history(conn)
            from musicmind.application.listening import combined_history
            combined_listening = combined_history(conn)
            listening_granularity = "month" if len(listening_by_year) < 4 else "year"

            top_artists = conn.execute(
                "SELECT COALESCE(real_artist, artist) as artist, SUM(play_count) as plays FROM tracks WHERE play_count > 0 AND artist IS NOT NULL AND artist != '' AND LOWER(COALESCE(real_artist, artist)) NOT IN ('various artists', 'va') GROUP BY COALESCE(real_artist, artist) ORDER BY plays DESC LIMIT ?",
                (artist_limit,),
            ).fetchall()

            top_genres = conn.execute(
                "SELECT tag, COUNT(*) as cnt FROM track_tags GROUP BY tag ORDER BY cnt DESC LIMIT ?",
                (genre_limit,),
            ).fetchall()
            genre_source = "tags"
            if not top_genres:
                top_genres = conn.execute(
                    "SELECT TRIM(genre) as tag, COUNT(*) as cnt FROM tracks "
                    "WHERE genre IS NOT NULL AND TRIM(genre) != '' "
                    "GROUP BY TRIM(genre) ORDER BY cnt DESC LIMIT ?",
                    (genre_limit,),
                ).fetchall()
                genre_source = "plex"

            # Metadata describes current collection artists, including artists with no
            # enrichment row. Old artist_meta entries must not inflate the collection.
            collection_artists = """
                WITH collection_artists AS (
                    SELECT DISTINCT COALESCE(NULLIF(real_artist, ''), artist) AS artist
                    FROM tracks WHERE COALESCE(NULLIF(real_artist, ''), artist) IS NOT NULL
                      AND TRIM(COALESCE(NULLIF(real_artist, ''), artist)) != ''
                ), collection_metadata AS (
                    SELECT a.artist, m.era, m.country, m.gender
                    FROM collection_artists a LEFT JOIN artist_meta m ON m.artist = a.artist
                )
            """
            by_era = conn.execute(
                collection_artists + "SELECT era, COUNT(*) as cnt FROM collection_metadata WHERE era != 'unknown' AND era IS NOT NULL GROUP BY era"
            ).fetchall()
            def decade_sort(row):
                match = re.match(r"\d+", row[0] or "")
                if not match:
                    return (1, row[0] or "")
                digits = match.group(0)
                decade = int(digits)
                if len(digits) <= 2:
                    decade += 2000 if decade < 30 else 1900
                return (0, decade)
            by_era.sort(key=decade_sort)

            # Raw per-string counts first (no LIMIT here -- limiting before
            # canonicalizing would let "US" and "United States" each occupy a
            # separate top-N slot instead of being counted as the same real
            # country). Canonicalization + LIMIT happens below, same pattern
            # as the /countries endpoint.
            by_country_raw = conn.execute(
                collection_artists + "SELECT country, COUNT(*) as cnt FROM collection_metadata WHERE country != 'unknown' AND country IS NOT NULL GROUP BY country"
            ).fetchall()

            by_gender = conn.execute(
                collection_artists + "SELECT COALESCE(NULLIF(TRIM(gender), ''), 'Unclassified') AS category, COUNT(*) as cnt FROM collection_metadata GROUP BY category ORDER BY cnt DESC, category"
            ).fetchall()

            total_tracks = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
            total_artists = conn.execute(
                collection_artists + "SELECT COUNT(*) FROM collection_artists"
            ).fetchone()[0]
            total_scrobbles = conn.execute("SELECT COUNT(*) FROM lastfm_scrobbles").fetchone()[
                0
            ]
            total_instrumental = conn.execute(
                "SELECT COUNT(*) FROM tracks WHERE is_instrumental = 1"
            ).fetchone()[0]


        from collections import Counter
        from musicmind.enrichment.country_aliases import canonicalize_country

        canonical_counts = Counter()
        for raw_country, cnt in by_country_raw:
            canonical = canonicalize_country(raw_country)
            if canonical:
                canonical_counts[canonical] += cnt
        by_country = sorted(canonical_counts.items(), key=lambda kv: -kv[1])[:country_limit]

        return (
            {
                "listening_by_year": [
                    {"year": r[0], "plays": r[1]} for r in listening_by_year
                ],
                "listening_by_month": [
                    {"month": r[0], "plays": r[1]} for r in listening_by_month
                ],
                "itunes_listening_by_year": itunes_listening['year'],
                "itunes_listening_by_month": itunes_listening['month'],
                "total_itunes_dated_plays": itunes_listening['total'],
                "combined_listening_by_year": combined_listening['year'],
                "combined_listening_by_month": combined_listening['month'],
                "total_known_dated_plays": combined_listening['total'],
                "listening_source_counts": combined_listening['sources'],
                "listening_duplicates_removed": combined_listening['duplicates'],
                "listening_granularity": listening_granularity,
                "top_artists": [{"artist": r[0], "plays": r[1]} for r in top_artists],
                "top_genres": [{"tag": r[0], "cnt": r[1]} for r in top_genres],
                "genre_source": genre_source,
                "by_era": [{"era": r[0], "cnt": r[1]} for r in by_era],
                "by_country": [{"country": r[0], "cnt": r[1]} for r in by_country],
                "by_gender": [{"gender": r[0], "cnt": r[1]} for r in by_gender],
                "stats": {
                    "total_tracks": total_tracks,
                    "total_artists": total_artists,
                    "total_scrobbles": total_scrobbles,
                    "total_instrumental": total_instrumental,
                },
            }
        )


    def genres(self):
        with self.db.connection() as conn:
            rows = conn.execute("""
                SELECT tag, COUNT(*) as cnt
                FROM track_tags
                GROUP BY tag
                ORDER BY cnt DESC
                LIMIT 200
            """).fetchall()
        return [{"tag": r[0], "count": r[1]} for r in rows]


    def countries(self):
        from collections import Counter
        from musicmind.enrichment.country_aliases import canonicalize_country

        with self.db.connection() as conn:
            rows = conn.execute("""
                SELECT country, COUNT(*) as cnt
                FROM artist_meta
                WHERE country IS NOT NULL AND country != 'unknown'
                GROUP BY country
            """).fetchall()

        # Fold raw variants (e.g. "United States" / "US" / "New York")
        # into one canonical entry per real country. Raw values not yet
        # in the alias map (canonicalize_country returns None) are
        # skipped, not surfaced as their own confusing entries.
        canonical_counts = Counter()
        for raw_country, cnt in rows:
            canonical = canonicalize_country(raw_country)
            if canonical:
                canonical_counts[canonical] += cnt

        result = [{"country": name, "count": cnt} for name, cnt in canonical_counts.items()]
        return (result)


    def playlist_audit_data(self, playlist_key):
        try:
            playlist = self.plex.fetch_playlist(playlist_key)
            items = playlist.items()
        except IntegrationUnavailable:
            raise
        except Exception as exc:
            raise NotFound("Could not load playlist.") from exc

        return {
            "title": playlist.title,
            "summary": playlist.summary or None,
            "editable": playlist_editable(playlist),
            "tracks": self._playlist_track_analysis(items),
        }

    def suggest_playlist_tracks(self, playlist_key: int):
        tracks = self.playlist_audit_data(playlist_key)["tracks"]
        keys = list(dict.fromkeys(track["rating_key"] for track in tracks))
        if not keys:
            return []
        seeds = dict.fromkeys((keys[0], keys[len(keys) // 2], keys[-1]))
        excluded = set(keys)
        matches = {}
        for seed in seeds:
            for track in self.engine.find_similar_by_track(seed, limit=16, exclude=excluded):
                key = str(track["rating_key"])
                if key in excluded:
                    continue
                previous = matches.get(key)
                if previous is None or track["score"] > previous["score"]:
                    matches[key] = track
        ranked = sorted(matches.values(), key=lambda track: (-track["score"], str(track["rating_key"])))
        return ranked[:12]

    def add_playlist_track(self, playlist_key: int, rating_key: int):
        with self.plex.edit_playlist(playlist_key) as playlist:
            self.plex.add_playlist_track(playlist, rating_key)

    def remove_playlist_track(self, playlist_key: int, entry_id: int):
        with self.plex.edit_playlist(playlist_key) as playlist:
            self.plex.remove_playlist_entry(playlist, entry_id)

    def reorder_playlist_by_bpm(self, playlist_key: int, *, descending: bool):
        with self.plex.edit_playlist(playlist_key) as playlist:
            tracks = self._playlist_track_analysis(playlist.items())
            current = [track["entry_id"] for track in tracks]
            if None in current or len(set(current)) != len(current):
                raise IntegrationUnavailable("Plex did not return distinct playlist entry IDs.")
            analyzed = sorted(
                (track for track in tracks if track["bpm"] is not None),
                key=lambda track: track["bpm"], reverse=descending,
            )
            ordered = [track["entry_id"] for track in analyzed]
            ordered += [track["entry_id"] for track in tracks if track["bpm"] is None]
            for index, entry_id in enumerate(ordered):
                if current[index] != entry_id:
                    after = ordered[index - 1] if index else None
                    self.plex.move_playlist_entry(playlist, entry_id, after)
                    current.remove(entry_id)
                    current.insert(index, entry_id)

    def _playlist_track_analysis(self, items):
        rating_keys = list(dict.fromkeys(str(t.ratingKey) for t in items))

        with self.db.connection() as conn:
            has_vi_results = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vi_results'"
                ).fetchone()
                is not None
            )

            data_by_key = {}
            if rating_keys:
                placeholders = ",".join("?" for _ in rating_keys)
                vi_select = "vi.p_voice, vi.verdict" if has_vi_results else "NULL, NULL"
                vi_join = (
                    "LEFT JOIN vi_results vi ON vi.rating_key = t.rating_key"
                    if has_vi_results
                    else ""
                )
                rows = conn.execute(
                    f"""
                    SELECT t.rating_key, COALESCE(t.real_artist, t.artist) as artist,
                           taf.bpm, taf.danceability, {vi_select}
                    FROM tracks t
                    LEFT JOIN track_audio_features taf ON taf.rating_key = t.rating_key
                    {vi_join}
                    WHERE t.rating_key IN ({placeholders})
                """,
                    rating_keys,
                ).fetchall()
                for row in rows:
                    data_by_key[row[0]] = row

        # Preserve the PLAYLIST's own track order, not SQL's arbitrary order —
        # the whole point of an audit is seeing the playlist as it actually is.
        tracks_out = []
        for t in items:
            rk = str(t.ratingKey)
            row = data_by_key.get(rk)
            tracks_out.append(
                {
                    "entry_id": t.playlistItemID,
                    "rating_key": rk,
                    "title": t.title,
                    "artist": (row[1] if row else t.grandparentTitle) or t.grandparentTitle,
                    "bpm": round(row[2], 1) if row and row[2] is not None else None,
                    "danceability": round(row[3], 2)
                    if row and row[3] is not None
                    else None,
                    "p_voice": round(row[4], 3) if row and row[4] is not None else None,
                    "vi_verdict": row[5] if row else None,
                }
            )

        return tracks_out

    def export_csv(self):
        """
        Dumps the enriched library data as a downloadable CSV -- AI tags,
        measured BPM/key/danceability, VI verdicts, play counts,
        real_artist. Data nobody else has, and exporting it makes the
        whole thing feel genuinely user-owned rather than locked inside
        a database only this app can read. From the July 2026 competitive
        positioning research (Music Manager for Plex comparison).
        """
        with self.db.connection() as conn:
            has_vi_results = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vi_results'"
                ).fetchone()
                is not None
            )

            vi_select = (
                "vi.verdict, vi.p_voice, vi.p_inst" if has_vi_results else "NULL, NULL, NULL"
            )
            vi_join = (
                "LEFT JOIN vi_results vi ON vi.rating_key = t.rating_key"
                if has_vi_results
                else ""
            )

            rows = conn.execute(f"""
                SELECT
                    t.rating_key,
                    t.title,
                    COALESCE(t.real_artist, t.artist) as artist,
                    t.album,
                    t.genre,
                    t.year,
                    t.play_count,
                    t.user_rating,
                    t.rating_count,
                    GROUP_CONCAT(DISTINCT tt.tag) as tags,
                    taf.bpm,
                    taf.key,
                    taf.scale,
                    taf.danceability,
                    {vi_select}
                FROM tracks t
                LEFT JOIN track_tags tt ON tt.rating_key = t.rating_key
                LEFT JOIN track_audio_features taf ON taf.rating_key = t.rating_key
                {vi_join}
                GROUP BY t.rating_key
                ORDER BY t.artist, t.album, t.title
            """).fetchall()

        return rows

    def synapse_status(self):
        """Plain status check — is a real run active, and how far along.
        No streaming, no long-lived connection — safe to poll anytime."""
        with self.db.connection() as conn:
            analyzed = conn.execute("SELECT COUNT(*) FROM track_audio_features").fetchone()[0]
            synapse_error_count = conn.execute(
                "SELECT COUNT(*) FROM synapse_errors"
            ).fetchone()[0]
            # VI errors live in a separate table (vi_results, verdict='ERROR')
            # -- since the July 2026 merge, this page needs to surface BOTH
            # failure sources, not just Synapse's. Found via a real run: the
            # Errors section showed nothing even while VI was actively
            # failing on real files (Bananarama, an Iggy Pop cluster).
            has_vi_results = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vi_results'"
                ).fetchone()
                is not None
            )
            vi_error_count = 0
            if has_vi_results:
                vi_error_count = conn.execute(
                    "SELECT COUNT(*) FROM vi_results WHERE verdict = 'ERROR'"
                ).fetchone()[0]
            errors = synapse_error_count + vi_error_count
            last_write_row = conn.execute(
                "SELECT MAX(analyzed_at) FROM track_audio_features"
            ).fetchone()

        seconds_since_last_write = None
        last_write = last_write_row[0] if last_write_row else None
        if last_write:
            try:
                last_dt = datetime.fromisoformat(last_write)
                seconds_since_last_write = int((datetime.now() - last_dt).total_seconds())
            except ValueError:
                pass

        return (
            {
                "running": any(
                    job.get("running", False) for job in
                    self.jobs.status_many(("synapse_full", "synapse_limited")).values()
                ),
                "analyzed": analyzed,
                "errors": errors,
                "seconds_since_last_write": seconds_since_last_write,
            }
        )


    def synapse_errors_view(self):
        """Returns BOTH Synapse's and VI's error tables as one combined,
        labeled JSON list, for display on the Synapse page. Since the
        July 2026 VI+Synapse merge, a track can fail either analysis
        independently -- this needs to surface both, not just Synapse's,
        or VI failures (real ones: Bananarama, an Iggy Pop timeout
        cluster) are invisible here even though they're real, tracked
        data sitting in vi_results."""
        with self.db.connection() as conn:
            synapse_rows = conn.execute("""
                SELECT rating_key, filepath, error, failed_at
                FROM synapse_errors
                ORDER BY failed_at DESC
                LIMIT 200
            """).fetchall()

            has_vi_results = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vi_results'"
                ).fetchone()
                is not None
            )
            vi_rows = []
            if has_vi_results:
                vi_rows = conn.execute("""
                    SELECT rating_key, title, artist, error, analyzed_at
                    FROM vi_results
                    WHERE verdict = 'ERROR'
                    ORDER BY analyzed_at DESC
                    LIMIT 200
                """).fetchall()

        combined = [
            {
                "type": "synapse",
                "rating_key": r[0],
                "label": r[1].split("/")[-1] if r[1] else r[0],
                "error": r[2],
                "at": r[3],
            }
            for r in synapse_rows
        ] + [
            {
                "type": "vi",
                "rating_key": r[0],
                "label": f"{r[2]} — {r[1]}" if r[1] or r[2] else r[0],
                "error": r[3],
                "at": r[4],
            }
            for r in vi_rows
        ]

        combined.sort(key=lambda e: e["at"] or "", reverse=True)
        return combined[:200]


    def admin_error_counts(self):
        """
        Live counts for the three real, persistent error sources --
        Synapse analysis failures, VI analysis failures, and
        fingerprinting failures. Found real (July 2026): once a track
        fails and gets an error row written, it's permanently excluded
        from future retry attempts (the same "already processed" logic
        that correctly prevents re-doing successful work also correctly-
        but-unhelpfully treats a transient failure -- a network hiccup, a
        500 error -- the same as a genuinely corrupt file forever, with no
        way to say "try this again" without a manual one-off script. This
        surfaces the real counts so Clear Errors (below) can act on them.
        """
        with self.db.connection() as conn:
            synapse_count = conn.execute("SELECT COUNT(*) FROM synapse_errors").fetchone()[0]

            has_vi_results = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vi_results'"
                ).fetchone()
                is not None
            )
            vi_count = 0
            if has_vi_results:
                vi_count = conn.execute(
                    "SELECT COUNT(*) FROM vi_results WHERE verdict = 'ERROR'"
                ).fetchone()[0]

            has_fingerprints = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='track_fingerprints'"
                ).fetchone()
                is not None
            )
            fingerprint_count = 0
            mbid_no_match_count = 0
            if has_fingerprints:
                fingerprint_count = conn.execute(
                    "SELECT COUNT(*) FROM track_fingerprints WHERE error IS NOT NULL"
                ).fetchone()[0]
                # Found real (July 2026): "no match" from AcoustID isn't
                # necessarily permanent -- its database is crowdsourced and
                # keeps growing, so a genuine no-match today could resolve
                # on its own after enough time passes (already handled
                # automatically). This lets it happen sooner, on demand.
                has_status_col = (
                    conn.execute(
                        "SELECT 1 FROM pragma_table_info('track_fingerprints') WHERE name='mbid_check_status'"
                    ).fetchone()
                    is not None
                )
                if has_status_col:
                    mbid_no_match_count = conn.execute(
                        "SELECT COUNT(*) FROM track_fingerprints WHERE mbid_check_status IS NOT NULL"
                    ).fetchone()[0]

        return (
            {
                "synapse": synapse_count,
                "vi": vi_count,
                "fingerprint": fingerprint_count,
                "mbid_no_match": mbid_no_match_count,
            }
        )


    def admin_clear_errors(self, source):
        """
        Deletes persistent error records for one specific source, making
        those tracks eligible for retry the next time the corresponding
        "Run Now" button is clicked -- same effect as the one-off manual
        clears done by hand several times tonight, now self-service.
        Deliberately separate per source (not one "clear everything"
        button) -- these are genuinely different failure types someone
        might want to retry independently. Deliberately does NOT
        auto-retrigger the analysis itself -- clears only, by design.
        """
        valid_sources = {
            "synapse": ("DELETE FROM synapse_errors", None),
            "vi": ("DELETE FROM vi_results WHERE verdict = 'ERROR'", "vi_results"),
            "fingerprint": (
                "DELETE FROM track_fingerprints WHERE error IS NOT NULL",
                "track_fingerprints",
            ),
            # UPDATE, not DELETE -- these rows hold real, valid fingerprint
            # data, only the "no match" determination itself should reset.
            "mbid_no_match": (
                "UPDATE track_fingerprints SET mbid_check_status = NULL, mbid_checked_at = NULL WHERE mbid_check_status IS NOT NULL",
                "track_fingerprints",
            ),
        }
        if source not in valid_sources:
            raise InvalidInput("Unknown error source")

        delete_sql, required_table = valid_sources[source]

        # Found real (July 2026): the default sqlite3.connect() with no
        # timeout at all means an immediate "database is locked" error if
        # ANYTHING else -- even something briefly checking the database at
        # the exact same moment -- happens to hold a write lock, instead
        # of waiting a reasonable amount like every other script in this
        # codebase already does.
        with self.db.connection() as conn:
            if required_table:
                exists = (
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (required_table,),
                    ).fetchone()
                    is not None
                )
                if not exists:
                    return {"cleared": 0}
            if source == "mbid_no_match" and not all(
                _table_has_column(conn, "track_fingerprints", column)
                for column in ("mbid_check_status", "mbid_checked_at")
            ):
                return {"cleared": 0}

            cursor = conn.execute(delete_sql)
            cleared = cursor.rowcount

        return {"cleared": cleared}

