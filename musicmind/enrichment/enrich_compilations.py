#!/usr/bin/env python3
"""
MusicMind for Plex - Compilation Track Enrichment
Reads TPE1 (track artist) from ID3 tags for Various Artists tracks
and stores real artist in tracks.real_artist field.
"""

import logging
from mutagen.id3 import ID3
from mutagen.flac import FLAC
from mutagen.mp4 import MP4


_log = logging.getLogger(__name__)



# --- Path translation (Plex host paths -> local paths) -----------------
# Needed when Plex runs on a different OS/machine than MusicMind
# (e.g. Plex on Windows + MusicMind in WSL or Docker). Configure
# PATH_MAP in config.py; longest prefix wins; backslashes converted.


def translate_path(p, path_map):
    if not p:
        return p
    for src in sorted(path_map, key=len, reverse=True):
        if p.startswith(src):
            p = path_map[src] + p[len(src) :]
            break
    if "\\" in p:
        p = p.replace("\\", "/")
    return p


BATCH_SIZE = 100


def get_file_path(plex, rating_key, path_map):
    try:
        track = plex.fetchItem(int(rating_key))
        return translate_path(track.media[0].parts[0].file, path_map)
    except:
        return None


def read_real_artist(path):
    try:
        if path.endswith(".mp3"):
            tags = ID3(path)
            tpe1 = tags.get("TPE1")
            return str(tpe1) if tpe1 else None
        elif path.endswith(".flac"):
            tags = FLAC(path)
            artist = tags.get("artist")
            return artist[0] if artist else None
        elif path.endswith((".m4a", ".mp4", ".aac")):
            tags = MP4(path)
            artist = tags.get("\xa9ART")
            return artist[0] if artist else None
    except Exception as e:
        return None
    return None


def run(conn, plex, path_map):
    _log.info("MusicMind for Plex - Compilation Enrichment")
    _log.info("=" * 50)


    # Get all compilation tracks not yet enriched
    rows = conn.execute("""
        SELECT rating_key, title, album
        FROM tracks
        WHERE (LOWER(artist) IN ('various artists', 'va', 'various', 'v/a')
           OR artist LIKE 'Various%')
          AND real_artist IS NULL
        ORDER BY album, title
    """).fetchall()

    total = len(rows)
    _log.info(f"Compilation tracks to enrich: {total}\n")

    done = 0
    found = 0
    not_found = 0

    for rating_key, title, album in rows:
        path = get_file_path(plex, rating_key, path_map)
        if not path:
            not_found += 1
            done += 1
            continue

        real_artist = read_real_artist(path)

        if real_artist and real_artist.lower() not in (
            "various artists",
            "va",
            "various",
            "v/a",
        ):
            conn.execute(
                "UPDATE tracks SET real_artist = ? WHERE rating_key = ?",
                (real_artist, rating_key),
            )
            found += 1
        else:
            not_found += 1

        done += 1
        if done % BATCH_SIZE == 0:
            conn.commit()
            _log.info(f"  {done}/{total} processed ({found} artists found)")

    conn.commit()
    _log.info(f"\nDone. {done} tracks processed.")
    _log.info(f"  Real artist found : {found}")
    _log.info(f"  Not found         : {not_found}")

    # Show sample results
    _log.info("\n=== Sample Results ===")
    for row in conn.execute("""
        SELECT title, album, real_artist
        FROM tracks
        WHERE real_artist IS NOT NULL
        LIMIT 15
    """):
        _log.info(f"  {row[2]:25s}  {row[0]} / {row[1]}")


def main():
    from musicmind.job_runtime import run_local

    return run_local("enrich_compilations")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
