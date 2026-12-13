"""Import retained, dated Plex music plays for the collection timeline."""
import logging
import argparse
from datetime import datetime
from musicmind.clients.database import Database
from musicmind.clients.database.history import init_plex_history


_log = logging.getLogger(__name__)


def collect_history(plex, db, library_name: str, account_id: int = 1) -> dict:
    library = plex.library.section(library_name)
    server_id = plex.machineIdentifier
    # Fetch before opening a write transaction; authentication failures must not
    # leave an incomplete import marked as successful.
    history = plex.history(librarySectionID=library.key, accountID=account_id)
    rows = []
    for item in history:
        if getattr(item, 'type', None) != 'track':
            continue
        played = getattr(item, 'viewedAt', None)
        history_key = getattr(item, 'historyKey', None)
        if not isinstance(played, datetime) or not history_key:
            continue
        rows.append((server_id, account_id, str(history_key), int(played.timestamp()),
                     str(item.ratingKey) if getattr(item, 'ratingKey', None) else None,
                     getattr(item, 'grandparentTitle', None), getattr(item, 'title', None)))
    with db.connection() as conn:
        init_plex_history(conn)
        result = conn.executemany('''INSERT OR IGNORE INTO plex_play_events
            (server_id,account_id,history_key,timestamp,rating_key,artist,title)
            VALUES (?,?,?,?,?,?,?)''', rows)
        added = result.rowcount if result is not None else 0
    dates = [row[3] for row in rows]
    return {'available': len(rows), 'added': added,
            'earliest': datetime.fromtimestamp(min(dates)).isoformat() if dates else None,
            'latest': datetime.fromtimestamp(max(dates)).isoformat() if dates else None}



def sync_history(plex, db_path: str, library_name: str, account_id: int = 1) -> dict:
    return collect_history(plex, Database(db_path), library_name, account_id)


def run(plex, db, library_name, account_id):
    result = collect_history(plex, db, library_name, account_id)
    _log.info(f"Plex history: {result['available']:,} dated music plays; {result['added']:,} added.")
    if result["earliest"]:
        _log.info(f"Available range: {result['earliest']} to {result['latest']}")
    else:
        _log.info("No retained music playback history was returned for this account.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account-id', type=int, default=1,
                        help='Plex local account ID (default: 1, server owner)')
    args = parser.parse_args()
    from musicmind.job_runtime import run_local

    return run_local("plex_history", ["--account-id", str(args.account_id)])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
