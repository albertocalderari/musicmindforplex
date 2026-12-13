"""Publish and verify the ordered daily mix in Plex."""


def update_daily_playlist(plex, rating_keys, library_name, summary):
    """Fetch every pick first, then update the playlist in place for Plexamp."""
    tracks = [plex.fetchItem(int(key)) for key in rating_keys]
    track_count = len(rating_keys)
    library_key = str(plex.library.section(library_name).key)
    if any(t.type != "track" or str(t.librarySectionID) != library_key for t in tracks):
        raise ValueError(f"All {track_count} picks must be available in the configured music library.")
    matches = [p for p in plex.playlists() if p.title == "For You"]
    if len(matches) > 1:
        raise ValueError("Multiple For You playlists exist; keep one before enabling daily refresh.")
    if matches:
        playlist = matches[0]
        if playlist.smart or playlist.playlistType != "audio":
            raise ValueError("For You must be a regular music playlist.")
        existing = playlist.items()
        wanted = {str(t.ratingKey) for t in tracks}
        present = {str(t.ratingKey) for t in existing}
        playlist.addItems([t for t in tracks if str(t.ratingKey) not in present])
        remove, kept = [], set()
        for track in existing:
            key = str(track.ratingKey)
            if key not in wanted or key in kept:
                remove.append(track)
            kept.add(key)
        for track in remove:
            playlist.removeItems([track])
            playlist.reload()
    else:
        playlist = plex.createPlaylist("For You", items=tracks)
    # A partial Plex failure leaves a pending run that retries the same picks.
    playlist.reload()  # PlexAPI caches items; verify a fresh server response.
    actual = playlist.items()
    if len(actual) != track_count or {str(t.ratingKey) for t in actual} != {str(t.ratingKey) for t in tracks}:
        raise RuntimeError(f"Plex did not save all {track_count} daily recommendations.")
    # Adding missing songs preserves the positions of songs already present.
    # Explicitly apply the new sequence while keeping the Plex playlist ID.
    for index, track in enumerate(tracks):
        if str(actual[index].ratingKey) != str(track.ratingKey):
            playlist.moveItem(track, after=tracks[index - 1] if index else None)
            playlist.reload()
            actual = playlist.items()
            if len(actual) != track_count or str(actual[index].ratingKey) != str(track.ratingKey):
                raise RuntimeError("Plex did not save the daily playlist order.")
    if [str(t.ratingKey) for t in actual] != [str(t.ratingKey) for t in tracks]:
        raise RuntimeError("Plex did not save the daily playlist order.")
    playlist.editSummary(summary)
