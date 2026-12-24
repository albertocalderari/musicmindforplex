"""Logs, database, gaps, audit, update, tests, and guide pages."""

import reflex as rx
from .components import panel, shell, track_preview_button
from .home import home_art


def logs_page(UI):
    return shell(UI, "Query Logs", "Recent searches, errors, and AI usage.",
                 panel("Recent queries", rx.button("Refresh", on_click=UI.logs_load),
                       rx.foreach(UI.logs, lambda entry: rx.box(
                           rx.hstack(rx.text(entry["timestamp"]), rx.text(entry["prompt"]),
                                     rx.badge(entry["count"].to_string()), justify="between"),
                           rx.cond(entry["error"] != "", rx.text(entry["error"], color="red")),
                           class_name="log-entry"))))


def query_page(UI):
    return shell(UI, "Database", "Read-only SQL for your MusicMind library.",
                 panel("Query", rx.text_area(value=UI.sql, on_change=UI.set_sql, width="100%"),
                       rx.button("Run query", on_click=UI.run_query, disabled=UI.busy)),
                 panel("Results", rx.hstack(rx.foreach(UI.query_columns, lambda col: rx.badge(col))),
                       rx.foreach(UI.query_rows, lambda row: rx.hstack(
                           rx.foreach(row, lambda cell: rx.text(cell)), class_name="query-row"))))


def gaps_page(UI):
    return shell(UI, "Missing from Your Collection", "Discover what belongs in your library.",
        rx.box(rx.text("COLLECTION GAPS", class_name="section-kicker"),
               rx.heading("Worth another listen.", size="7"),
               rx.text("Artists you’ve played at least 50 times on Last.fm that are missing from your Plex library.",
                       class_name="gaps-intro-copy"),
               rx.hstack(rx.badge(UI.gaps.length().to_string() + " missing artists"),
                         rx.button("Refresh list", on_click=UI.gaps_load, variant="outline"),
                         align="center", gap="3"), class_name="gaps-intro"),
        rx.foreach(UI.gap_buckets, lambda bucket:
            rx.el.details(
                rx.el.summary(rx.hstack(
                    rx.box(rx.heading(bucket["label"].to(str), size="4"),
                           rx.text(bucket["description"].to(str), class_name="gap-category-copy")),
                    rx.hstack(rx.text(bucket["count"].to_string() + " artists"),
                              rx.icon("chevron-down", size=18), align="center", gap="3"),
                    justify="between", align="center")),
                rx.cond(bucket["count"].to(int) > 0,
                    rx.box(rx.foreach(bucket["artists"].to(list[dict]), lambda artist:
                        rx.hstack(rx.text(artist["artist"].to(str)),
                                  rx.text(artist["scrobbles"].to_string() + " plays", class_name="gap-play-count"),
                                  justify="between", class_name="gap-artist-row")), class_name="gap-artists"),
                    rx.text("No missing artists in this category.", class_name="gap-category-copy")),
                open=bucket["key"] == "worth_acquiring", class_name="gap-category")),
        rx.cond(UI.gaps.length() == 0,
            rx.text("No gaps recorded yet. Run Find collection gaps under Admin → Individual tasks → Analysis.",
                    class_name="gaps-empty"), rx.fragment()))


def playlist_edit_controls(UI):
    return rx.vstack(
        rx.hstack(
            rx.button("BPM low to high",
                      on_click=UI.queue_playlist_edit(UI.loaded_playlist_key, "ascending", ""),
                      disabled=UI.playlist_pending, variant="outline",
                      aria_pressed=UI.playlist_bpm_order == "ascending",
                      class_name="audit-order"),
            rx.button("BPM high to low",
                      on_click=UI.queue_playlist_edit(UI.loaded_playlist_key, "descending", ""),
                      disabled=UI.playlist_pending, variant="outline",
                      aria_pressed=UI.playlist_bpm_order == "descending",
                      class_name="audit-order"),
            wrap="wrap",
        ),
        rx.text("Tracks without BPM go at the end.", class_name="audit-caption"),
        rx.hstack(
            rx.input(value=UI.playlist_track_query, on_change=UI.set_playlist_track_query,
                     placeholder="Search track titles", aria_label="Track title", max_length=256,
                     disabled=UI.playlist_pending),
            rx.button("Find tracks to add", on_click=UI.search_playlist_tracks, disabled=UI.playlist_pending),
            rx.button("Suggest tracks", variant="outline",
                      on_click=UI.suggest_playlist_tracks(UI.loaded_playlist_key),
                      disabled=UI.playlist_pending | (UI.audit_tracks.length() == 0)),
            wrap="wrap",
        ),
        rx.cond(UI.playlist_showing_suggestions & (UI.playlist_track_matches.length() > 0),
                rx.text("Matches for this playlist", class_name="audit-caption")),
        rx.foreach(UI.playlist_track_matches, lambda match: playlist_match_row(UI, match)),
        rx.cond(UI.playlist_additions.length() > 0,
            rx.vstack(rx.text("Tracks to add", class_name="audit-caption"),
                rx.foreach(UI.playlist_additions, lambda track: rx.hstack(
                    rx.text(track["label"], class_name="audit-match-label"),
                    track_preview_button(track["key"], track["label"]),
                    rx.button("Undo", size="1", variant="ghost", disabled=UI.playlist_pending,
                              aria_label="Undo adding " + track["label"],
                              on_click=UI.queue_playlist_edit(UI.loaded_playlist_key, "undo_add", track["key"])),
                    align="center", class_name="audit-match-row")),
                align="start", width="100%")),
        spacing="2", align="start",
    )


def playlist_match_row(UI, match):
    return rx.hstack(
        rx.text(match["label"], class_name="audit-match-label"),
        track_preview_button(match["key"], match["label"]),
        rx.cond(
            UI.playlist_rating_keys.contains(match["key"]),
            rx.hstack(rx.icon("check", size=15, aria_hidden=True),
                      rx.text(rx.cond(UI.playlist_added_keys.contains(match["key"]), "Queued", "In playlist")),
                      class_name="audit-match-status", spacing="1", align="center"),
            rx.icon_button(
                rx.icon("plus", size=18, aria_hidden=True), variant="soft", radius="full",
                aria_label="Add " + match["label"], title="Add track",
                disabled=UI.playlist_pending, class_name="audit-match-add",
                on_click=UI.queue_playlist_edit(UI.loaded_playlist_key, "add", match["key"]),
            ),
        ),
        class_name="audit-match-row", align="center",
    )


def playlist_save_bar(UI):
    return rx.cond(
        UI.playlist_has_changes,
        rx.box(
            rx.box(
                rx.text(rx.cond(UI.playlist_pending, "Saving to Plex…", "Unsaved changes"),
                        class_name="audit-save-title", role="status"),
                rx.box(
                    rx.cond(UI.playlist_additions.length() > 0,
                            rx.text(UI.playlist_additions.length().to_string() + " to add")),
                    rx.cond(UI.playlist_removals.length() > 0,
                            rx.text(UI.playlist_removals.length().to_string() + " to remove")),
                    rx.cond(UI.playlist_bpm_order != "",
                            rx.text(rx.cond(UI.playlist_bpm_order == "ascending",
                                            "BPM low to high", "BPM high to low"))),
                    class_name="audit-save-summary",
                ),
                class_name="audit-save-info",
            ),
            rx.box(
                rx.button("Discard", aria_label="Discard playlist changes", variant="ghost",
                          class_name="audit-save-discard", on_click=UI.discard_playlist_changes,
                          disabled=UI.playlist_pending),
                rx.button("Save to Plex", on_click=UI.save_playlist_changes(UI.loaded_playlist_key),
                          disabled=UI.playlist_pending, loading=UI.playlist_pending),
                class_name="audit-save-actions",
            ),
            rx.cond(UI.playlist_error != "", rx.callout(UI.playlist_error, role="alert",
                                                       class_name="audit-save-error")),
            class_name="audit-save-bar",
        ),
    )


def playlist_track_actions(UI, track):
    removed = UI.playlist_removals.contains(track["entry_id"])
    editable = UI.audit.get("editable", False).to(bool) & (track["entry_id"] != "")
    return rx.hstack(
        track_preview_button(track["rating_key"], track["title"]),
        rx.cond(editable, rx.cond(
            removed,
            rx.icon_button(rx.icon("undo-2", size=15), size="1", variant="ghost", class_name="audit-track-action",
                           aria_label="Undo removing " + track["title"], title="Undo removal",
                           disabled=UI.playlist_pending,
                           on_click=UI.queue_playlist_edit(UI.loaded_playlist_key, "undo_remove", track["entry_id"])),
            rx.icon_button(rx.icon("x", size=15), size="1", variant="ghost", class_name="audit-track-action",
                           aria_label="Remove " + track["title"] + " from playlist", title="Remove track",
                           disabled=UI.playlist_pending,
                           on_click=UI.queue_playlist_edit(UI.loaded_playlist_key, "remove", track["entry_id"])),
        )),
        align="center", justify="end", spacing="2",
    )


def audit_page(UI):
    return shell(UI, "Manage playlists", "Edit Plex playlists and inspect track analysis.",
                 panel("Select playlist",
                     rx.hstack(rx.input(value=UI.playlist_key, on_change=UI.set_playlist_key,
                                        placeholder="Playlist key", aria_label="Plex playlist ID",
                                        disabled=UI.playlist_pending | UI.playlist_has_changes),
                               rx.button("Open playlist", on_click=UI.audit_load,
                                         disabled=UI.playlist_pending | UI.playlist_has_changes),
                               wrap="wrap"),
                     rx.box(rx.foreach(UI.playlists, lambda p: rx.button(p["title"],
                         on_click=UI.select_playlist(p["key"].to(str)),
                         disabled=UI.playlist_pending | UI.playlist_has_changes,
                         variant="outline", class_name="playlist-choice")),
                         class_name="playlist-choices")),
                 rx.cond((UI.playlist_error != "") & ~UI.playlist_has_changes,
                         rx.callout(UI.playlist_error, role="alert")),
                 rx.cond(UI.playlist_feedback != "", rx.text(UI.playlist_feedback, role="status")),
                 rx.cond(UI.audit.contains("title"),
                     panel(UI.audit.get("title", "").to(str),
                         rx.cond(UI.audit.get("summary", ""),
                                 rx.text(UI.audit.get("summary", ""), class_name="audit-summary"), rx.fragment()),
                         rx.cond(UI.audit.get("editable", False).to(bool), playlist_edit_controls(UI),
                                 rx.text("Only music playlists with a fixed track list can be edited.",
                                         class_name="audit-caption")),
                         rx.text(UI.audit_tracks.length().to_string() + " tracks · — means analysis is unavailable",
                                 class_name="audit-caption"),
                         rx.box(rx.table.root(
                             rx.table.header(rx.table.row(*[rx.table.column_header_cell(label)
                                 for label in ["#", "Track", "Artist", "BPM", "Danceability", "Voice probability", "Classification"]],
                                 rx.table.column_header_cell("Actions", class_name="audit-actions-cell", align="right"))),
                             rx.table.body(rx.foreach(UI.audit_tracks, lambda track: rx.table.row(
                                 rx.table.cell(track["number"]),
                                 rx.table.cell(rx.text(track["title"], text_decoration=rx.cond(
                                     UI.playlist_removals.contains(track["entry_id"]), "line-through", "none"))),
                                 *[rx.table.cell(track[key]) for key in
                                   ["artist", "bpm", "danceability", "voice", "verdict"]],
                                 rx.table.cell(playlist_track_actions(UI, track), class_name="audit-actions-cell")))),
                             width="100%"), class_name="audit-table"),
                         playlist_save_bar(UI)),
                     rx.text("Select a playlist to see its tracks.", class_name="audit-caption")))


def tests_page(UI):
    return shell(UI, "Tests", "Check library integrity and enrichment results.",
                 panel("Script tests", rx.box(*[
                     rx.box(rx.hstack(rx.heading(label, size="3"),
                                      rx.button("Run test", on_click=UI.start_job(key)),
                                      justify="between", align="center", class_name="test-row-head"),
                            rx.text(detail, class_name="test-description"),
                            class_name="test-card")
                     for key, label, detail in [
                         ("mb_dry_run", "🔍 MusicBrainz — Dry Run",
                          "Checks three artists without writing to the database."),
                         ("mb_limited_run", "🔍 MusicBrainz — Limited Real Run",
                          "Enriches at most one artist, or reports that none need enrichment."),
                         ("ai_dry_run", "🤖 AI Fallback — Dry Run",
                          "Checks three artists without writing to the database."),
                         ("ai_limited_run", "🤖 AI Fallback — Limited Real Run",
                          "Updates at most one artist, or reports that none need enrichment."),
                     ]], class_name="test-grid")),
                 panel("Data integrity checks",
                       rx.text("Instant database checks. These do not change any data.",
                               class_name="test-description"),
                       rx.box(*[rx.box(rx.text(label, class_name="test-check-label"),
                                      rx.button("Check", on_click=UI.run_assertion(key)),
                                      class_name="test-check")
                                for key, label in [
                                    ("mbid_has_country", "Every MusicBrainz artist has a country"),
                                    ("no_null_era", "No artist has a missing era value"),
                                    ("unmatched_artists_not_in_meta",
                                     "No artist is both matched and marked unmatched"),
                                ]], class_name="test-check-list")),
                 panel("Result", rx.code_block(UI.audit.to_string(), language="json")),
                 panel("Test output", rx.button("Refresh", on_click=UI.job_load),
                       rx.code_block(UI.job_log, language="text")))


def guide_page(UI):
    return shell(UI, "Guide", "How to get the most from MusicMind.",
                 home_art(),
                 rx.box(rx.markdown(UI.guide_text), class_name="guide-prose"))


