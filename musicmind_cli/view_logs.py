#!/usr/bin/env python3.12
"""
MusicMind for Plex - Query Log Viewer (CLI)

Quick command-line view into query_log, since the web /logs page
isn't always the fastest way to check what just happened.

Usage:
    python3.12 -m musicmind.view_logs                # last 10 queries, summary view
    python3.12 -m musicmind.view_logs --limit 25      # last 25
    python3.12 -m musicmind.view_logs --id 42         # full detail on one entry
                                             #   (prompt, tags, filters,
                                             #    raw OpenAI request/response)
    python3.12 -m musicmind.view_logs --analyze 42    # WHY did this query return what
                                             #   it did — per-tag live match
                                             #   counts, active filters, and
                                             #   a live re-run of the exact
                                             #   same search right now
"""

import logging
import sys
import json

from musicmind.clients.database import Database
from musicmind.config import load_bootstrap
from musicmind.application.playlist import search_tracks


_log = logging.getLogger(__name__)


def show_summary(conn, limit):
    rows = conn.execute(
        """
        SELECT id, timestamp, prompt, intent, result_count, cost_usd, duration_ms, error
        FROM query_log
        ORDER BY id DESC
        LIMIT ?
    """,
        (limit,),
    ).fetchall()

    if not rows:
        _log.info("No query log entries yet.")
        return

    _log.info(
        f"{'ID':<5} {'Time':<20} {'Intent':<14} {'Results':<8} {'Cost':<9} {'ms':<7} Prompt"
    )
    _log.info("-" * 105)
    for rid, ts, prompt, intent, result_count, cost, duration_ms, error in rows:
        rc = str(result_count) if result_count is not None else "—"
        cost_str = f"${cost:.5f}" if cost is not None else "—"
        dur = str(duration_ms) if duration_ms is not None else "—"
        intent_str = intent or "—"
        prompt_short = (prompt or "")[:35]
        flag = " ❌" if error else ""
        _log.info(
            f"{rid:<5} {ts:<20} {intent_str:<14} {rc:<8} {cost_str:<9} {dur:<7} {prompt_short}{flag}"
        )

    _log.info(f"\n{len(rows)} entries shown. Use --id N for full detail on one.")


def show_detail(conn, entry_id):
    row = conn.execute(
        """
        SELECT id, timestamp, prompt, intent, tags, filters, result_count,
               duration_ms, error, openai_request, openai_response,
               prompt_tokens, completion_tokens, cost_usd
        FROM query_log
        WHERE id = ?
    """,
        (entry_id,),
    ).fetchone()

    if not row:
        _log.info(f"No query_log entry with id={entry_id}")
        return

    (
        rid,
        ts,
        prompt,
        intent,
        tags,
        filters,
        result_count,
        duration_ms,
        error,
        openai_request,
        openai_response,
        prompt_tokens,
        completion_tokens,
        cost_usd,
    ) = row

    _log.info("=" * 70)
    _log.info(f"Query Log #{rid}  ({ts})")
    _log.info("=" * 70)
    _log.info(f"Prompt:       {prompt}")
    _log.info(
        f"Intent:       {intent or '(not classified — pre-centralized-logging entry)'}"
    )
    _log.info(f"Tags:         {tags}")
    _log.info(f"Filters:      {filters}")
    _log.info(f"Result count: {result_count}")
    _log.info(f"Duration:     {duration_ms} ms")
    if error:
        _log.info(f"Error:        {error}")
    _log.info(
        f"API stats:    {prompt_tokens} prompt tokens, "
        f"{completion_tokens} completion tokens, ${cost_usd:.6f}"
        if cost_usd is not None
        else "API stats:    n/a"
    )
    _log.info("-" * 70)
    _log.info("Request sent to OpenAI:")
    _log.info(openai_request or "(none)")
    _log.info("-" * 70)
    _log.info("Raw response from OpenAI:")
    _log.info(openai_response or "(none)")
    _log.info("=" * 70)


def show_analysis(conn, db, entry_id):
    """
    Explains WHY a query returned what it did: how many tracks each
    stored tag matches right now (live, not at query time — the
    library may have changed since), what filters were active, and a
    live re-run of the exact same search to show the current real
    result count.
    """
    row = conn.execute(
        """
        SELECT prompt, intent, tags, filters, result_count, buckets
        FROM query_log WHERE id = ?
    """,
        (entry_id,),
    ).fetchone()

    if not row:
        _log.info(f"No query_log entry with id={entry_id}")
        return

    prompt, intent, tags_json, filters_json, logged_count, buckets_json = row
    tags = json.loads(tags_json) if tags_json else []
    filters = json.loads(filters_json) if filters_json else {}
    buckets = json.loads(buckets_json) if buckets_json else []

    _log.info("=" * 70)
    _log.info(f'Analyzing Query Log #{entry_id}: "{prompt}"')
    _log.info("=" * 70)
    _log.info(f"Intent: {intent or '(not classified — pre-centralized-logging entry)'}")
    _log.info(f"Logged result count (at the time): {logged_count}")
    if buckets:
        _log.info(f"Genre buckets selected: {', '.join(buckets)}")
    else:
        _log.info("Genre buckets selected: none (full library tag pool)")
    _log.info("")

    if tags:
        _log.info(f"Tags used ({len(tags)}) — live match count in track_tags:")
        for tag in tags:
            count = conn.execute(
                "SELECT COUNT(*) FROM track_tags WHERE tag LIKE ?", (f"%{tag}%",)
            ).fetchone()[0]
            flag = "  ⚠️  no tracks have this tag" if count == 0 else ""
            _log.info(f"  {tag:<20} {count:>6} tracks{flag}")
    else:
        _log.info("No tags were used for this query (filter-only or a search")
        _log.info("intent that never called the tag classifier, e.g. title/")
        _log.info("artist/year search or a lastfm: date query).")
    _log.info("")

    active_filters = {k: v for k, v in filters.items() if v not in (None, False, "")}
    if active_filters:
        _log.info("Active filters:")
        for k, v in active_filters.items():
            _log.info(f"  {k}: {v}")
    else:
        _log.info("No filters were active beyond defaults.")
    _log.info("")

    _log.info("Re-running this exact search RIGHT NOW (live, current library)...")
    try:
        live_tracks = search_tracks(db, tags, filters)
        _log.info(f"  -> {len(live_tracks)} tracks match today")
        if logged_count is not None and len(live_tracks) != logged_count:
            _log.info(f"  (differs from the {logged_count} logged at query time —")
            _log.info("   library has changed since, or this run predates the")
            _log.info("   result_count fix and was never accurately logged)")
    except Exception as e:
        _log.info(f"  -> search_tracks() raised an exception: {e}")
    _log.info("=" * 70)


def main():
    db = Database(load_bootstrap().db_path)
    with db.connection() as conn:
        if "--analyze" in sys.argv:
            entry_id = int(sys.argv[sys.argv.index("--analyze") + 1])
            show_analysis(conn, db, entry_id)
        elif "--id" in sys.argv:
            entry_id = int(sys.argv[sys.argv.index("--id") + 1])
            show_detail(conn, entry_id)
        else:
            limit = 10
            if "--limit" in sys.argv:
                limit = int(sys.argv[sys.argv.index("--limit") + 1])
            show_summary(conn, limit)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
