# 08 · For You recovery and listening checks

**Owner** Integration. Own [daily selection](../../musicmind/application/for_you.py), its schema and [regressions](../../tests/test_for_you.py). Coordinate schedule cutover with 03 and the manual playlist safeguard with 06.

- The first eligible check considers plays since publication. A qualifying play skips that local day's refresh. Persist the check boundary per playlist, server and account. On later days only new plays can defer the refresh. A retry that day must preserve the skip. Preserve the pre-publication recheck and fail closed on history errors. Track plays are a proxy and can originate outside the playlist.
- A completed day's data is a recovery record. Check actual Plex membership and order before declaring success. Restore missing or stale unplayed mixes from saved picks without another OpenAI request. Avoid changing a played mix. Reject ambiguous duplicate playlists, smart playlists and invalid library items.
- Exclude unpublished pending runs from freshness calculations. Preserve exact order, 30 owned tracks, varied openers, date, news, anniversaries, structured validation, bounded retries and personal fallback. Keep the existing playlist ID. Prevent manual creation from deleting it.
- Test a single play across successive midnights, repeat plays, same-day retries, publication failure, deleted and reordered playlists, history outages, DST, concurrent execution and a play arriving during selection. Use fake Plex and OpenAI clients. Verify the dispatcher preserves London midnight by default.

**Handoff** Record the meaning of each status for 03. Ensure retries reuse the saved payload and never count a skipped day as a publication.
