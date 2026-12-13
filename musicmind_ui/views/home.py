"""Home page and playlist discovery components."""

import reflex as rx
from .components import (
    BUCKETS,
    filter_input,
    filter_select,
    panel,
    shell,
    track_row,
)


def home_art():
    return rx.box(
        rx.text("SIDE A  /  OPEN SESSION", class_name="home-art-kicker"),
        rx.heading("Follow the\nfeeling.", class_name="home-art-title"),
        rx.text("A good playlist starts with a little curiosity.", class_name="home-art-caption"),
        rx.box(rx.box(class_name="sound-wave wave-a"),
               rx.box(class_name="sound-wave wave-b"),
               rx.box(class_name="sound-wave wave-c"),
               rx.box(class_name="sound-wave wave-d"),
               rx.box(class_name="sound-wave wave-e"),
               rx.box(class_name="sound-wave wave-f"),
               rx.box(class_name="home-art-record"),
               rx.box(class_name="home-art-label"),
               class_name="home-art-visual", aria_hidden="true"),
        class_name="home-art-tile",
    )


def home_visual_gallery():
    return rx.box(
        rx.box(rx.box(class_name="gallery-disc"), rx.box(class_name="gallery-label"),
               rx.text("A / 01", class_name="gallery-mark"), class_name="gallery-art gallery-vinyl"),
        rx.box(rx.box(class_name="gallery-sun"), rx.box(class_name="gallery-horizon"),
               rx.text("GOLDEN HOUR", class_name="gallery-mark"), class_name="gallery-art gallery-sunset"),
        rx.box(rx.box(class_name="gallery-wave wave-one"), rx.box(class_name="gallery-wave wave-two"),
               rx.box(class_name="gallery-wave wave-three"),
               rx.text("STEREO / 02", class_name="gallery-mark"), class_name="gallery-art gallery-wave-card"),
        class_name="home-visual-gallery", aria_hidden="true",
    )


def home_stat(UI, label: str, key: str, detail: str, accent: str):
    return rx.box(rx.text(label, class_name="home-stat-label"),
                  rx.text(UI.home_stats_display.get(key, "0"), class_name="home-stat-value"),
                  rx.text(detail, class_name="home-stat-detail"),
                  class_name=f"home-stat {accent}")


def for_you_refresh(UI):
    pending = UI.pending_jobs.contains("for_you_refresh")
    blocked = (pending | UI.running_jobs.contains("for_you_refresh")
               | UI.running_jobs.contains("for_you")
               | UI.running_jobs.contains("plex_history")
               | UI.running_jobs.contains("fullsync"))
    status = UI.job_states.get("for_you_refresh", "")
    error = UI.job_errors.get("for_you_refresh", "")
    feedback = rx.cond(
        error != "", error,
        rx.match(status,
                 ("", ""),
                 ("No recorded result / interrupted", ""),
                 ("Failed", ""),
                 status),
    )
    return rx.box(
        rx.box(
            rx.heading("For You", size="4"),
            rx.text("Every day, MusicMind automatically creates a fresh mix of 30 songs "
                    "inspired by what you listen to and what’s happening today.",
                    class_name="home-tool-copy"),
            rx.cond(UI.for_you_playlist_url != "",
                    rx.link("Open in Plex ↗", href=UI.for_you_playlist_url, is_external=True,
                            class_name="home-for-you-open")),
            rx.cond(UI.for_you_last_refreshed != "",
                    rx.text("Last refreshed ", UI.for_you_last_refreshed,
                            class_name="home-for-you-note")),
            rx.box(
                rx.text("Refresh replaces your daily mix in Plex.", id="for-you-refresh-note",
                        class_name=rx.cond(feedback == "", "home-for-you-note", "sr-only")),
                rx.text(feedback, class_name="home-for-you-status", role="status"),
                class_name="home-for-you-feedback",
            ),
        ),
        rx.box(
            rx.box(
                rx.text("TODAY’S MIX", class_name="home-for-you-sleeve-label"),
                rx.text("30", class_name="home-for-you-sleeve-number"),
                class_name="home-for-you-sleeve", aria_hidden="true",
            ),
            rx.button(
                rx.cond(UI.running_jobs.contains("for_you_refresh"), "Refreshing…", "Refresh mix"),
                variant="outline", size="1", class_name="home-for-you-refresh",
                aria_describedby="for-you-refresh-note",
                on_click=UI.start_job("for_you_refresh"),
                disabled=blocked, loading=pending,
            ),
            class_name="home-for-you-controls",
        ),
        class_name="home-tool home-for-you-action",
    )


def home(UI):
    return shell(UI, "", "",
        rx.box(
            home_visual_gallery(),
            panel("What are you in the mood for?",
                rx.input(value=UI.prompt, on_change=UI.set_prompt,
                         placeholder="sunny day driving with the windows down…", size="3", width="100%"),
                rx.text("Describe a mood, artist, title, or year.", class_name="home-helper"),
                rx.button("Find tracks", on_click=UI.preview, disabled=UI.busy),
                rx.box(
                    rx.hstack(rx.button("Tune the search", rx.cond(UI.filters_open,
                                                                    rx.icon("chevron-up", size=16),
                                                                    rx.icon("chevron-down", size=16)),
                                        on_click=UI.toggle_filters, variant="outline",
                                        aria_expanded=UI.filters_open, class_name="tune-search-button"),
                              justify="center", align="center", class_name="inline-filter-toggle"),
                    rx.cond(UI.filters_open,
                        rx.box(
                            rx.box(rx.box(rx.text("PLAYLIST ORDER", class_name="filter-group-kicker"),
                                          rx.select(["BPM flow", "BPM ascending", "BPM descending", "Best match"],
                                                    value=UI.filters.get("order", "BPM flow"),
                                                    on_change=lambda value: UI.set_filter("order", value),
                                                    width="100%"), class_name="order-control"),
                                   rx.text(rx.match(UI.filters.get("order", "BPM flow"),
                                                    ("BPM ascending", "Start slow and build steadily."),
                                                    ("BPM descending", "Start fast and ease down."),
                                                    ("Best match", "Keep the search ranking."),
                                                    "Rise to a peak, then wind down. Tracks without BPM go last."),
                                           class_name="order-description"),
                                   class_name="filter-order-row"),
                            rx.hstack(*[rx.button(section, on_click=UI.set_filter_section(section),
                                                  variant="ghost", class_name=rx.cond(UI.filter_section == section,
                                                                                       "filter-tab is-active", "filter-tab"))
                                        for section in ("Sound", "Context", "Limits")], class_name="filter-tabs"),
                            rx.cond(UI.filter_section == "Sound",
                                rx.box(rx.box(filter_select(UI, "Genre", "genre", UI.genre_names),
                                              filter_input(UI, "Minimum BPM", "bpm_min"),
                                              filter_input(UI, "Maximum BPM", "bpm_max"),
                                              filter_select(UI, "Danceability", "danceability", ["low", "medium", "high"]),
                                              filter_input(UI, "Vocal tolerance", "vocal_tolerance", "0.55"),
                                              class_name="filter-grid"),
                                       rx.checkbox("Instrumental only", checked=UI.instrumental,
                                                   on_change=UI.set_instrumental),
                                       rx.hstack(rx.button("Genre families", rx.cond(UI.genre_families_open,
                                                                                      rx.icon("chevron-up", size=16),
                                                                                      rx.icon("chevron-down", size=16)),
                                                           on_click=UI.toggle_genre_families, variant="ghost",
                                                           aria_expanded=UI.genre_families_open,
                                                           class_name="genre-families-toggle"),
                                                 rx.cond(UI.buckets.length() > 0,
                                                         rx.badge(UI.buckets.length().to_string(), " selected"),
                                                         rx.fragment()),
                                                 class_name="genre-families-head"),
                                       rx.cond(UI.genre_families_open,
                                               rx.box(*[rx.checkbox(bucket, on_change=lambda enabled, b=bucket: UI.toggle_bucket(b, enabled))
                                                        for bucket in BUCKETS], class_name="bucket-grid"),
                                               rx.box()),
                                       class_name="filter-section"), rx.box()),
                            rx.cond(UI.filter_section == "Context",
                                rx.box(rx.box(filter_input(UI, "From year", "min_year"),
                                              filter_input(UI, "To year", "max_year"),
                                              filter_select(UI, "Country", "country", UI.country_names),
                                              filter_select(UI, "Gender", "gender", ["female", "male", "mixed"]),
                                              filter_select(UI, "Era", "era", ["50s", "60s", "70s", "80s", "90s", "00s", "10s", "20s"]),
                                              class_name="filter-grid"), class_name="filter-section"), rx.box()),
                            rx.cond(UI.filter_section == "Limits",
                                rx.box(rx.box(filter_input(UI, "Tracks", "limit"),
                                              filter_input(UI, "Tracks per artist", "max_per_artist"),
                                              filter_input(UI, "Minimum plays", "min_plays"),
                                              filter_input(UI, "Maximum plays", "max_plays"),
                                              filter_select(UI, "Minimum rating", "min_rating", ["2", "4", "6", "8", "10"]),
                                              class_name="filter-grid"),
                                       rx.checkbox("Unplayed only", checked=UI.unplayed,
                                                   on_change=UI.set_unplayed),
                                       class_name="filter-section"), rx.box()),
                            class_name="filter-content"),
                        rx.box()),
                    class_name="inline-filters"),
                class_name="home-prompt-panel"),
            class_name="home-feature"),
        rx.box(
            rx.box(rx.text("ANOTHER WAY IN", class_name="section-kicker"),
                   rx.heading("Start with something specific.", class_name="home-lower-title"),
                   rx.box(
                       rx.box(rx.heading("A track or artist", size="4"),
                              rx.text("Find a familiar sound and follow it somewhere new.", class_name="home-tool-copy"),
                              rx.hstack(rx.input(value=UI.based_on_query, on_change=UI.set_based_on_query,
                                                 placeholder="Search tracks or artists…"),
                                        rx.button("Search", on_click=UI.search_seed), class_name="home-tool-form"),
                              rx.box(rx.foreach(UI.suggestions,
                                                lambda item: rx.button(item["label"],
                                                                       on_click=UI.select_seed(item),
                                                                       variant="ghost", width="100%")),
                                     class_name="home-suggestions"),
                              class_name="home-tool"),
                       rx.box(rx.heading("A date worth revisiting", size="4"),
                              rx.text("Make a playlist from what you heard around that day.", class_name="home-tool-copy"),
                              rx.hstack(rx.input(type="date", value=UI.on_this_day,
                                                 on_change=UI.set_on_this_day),
                                        rx.button("Find tracks", on_click=UI.find_on_this_day),
                                        class_name="home-tool-form"),
                              class_name="home-tool"),
                       for_you_refresh(UI),
                       class_name="home-tools"),
                   class_name="home-ways"),
            rx.box(rx.hstack(rx.box(rx.text("ALREADY IN PLEX", class_name="section-kicker"),
                                   rx.heading("Your playlists", class_name="home-lower-title")),
                             rx.cond(UI.has_more_playlists,
                                     rx.button(rx.cond(UI.show_all_playlists, "Show fewer", "Show all"),
                                               on_click=UI.toggle_all_playlists, variant="ghost",
                                               class_name="home-playlist-toggle"),
                                     rx.fragment()),
                             justify="between", align="end", class_name="home-playlist-head"),
                   rx.text(UI.playlists.length(), " playlists in your library", class_name="home-playlist-count"),
                   rx.box(rx.foreach(UI.visible_playlists,
                                     lambda item: rx.hstack(rx.link(item["title"], href=item["url"], is_external=True),
                                                            rx.text(item["trackCount"].to_string(), class_name="home-playlist-size"),
                                                            class_name="playlist-row", justify="between")),
                          class_name="home-playlist-list"),
                   class_name="home-playlists"),
            class_name="home-lower"),
        rx.cond(UI.has_searched,
                rx.box(rx.hstack(rx.box(rx.text("READY TO MAKE", class_name="section-kicker"),
                                      rx.heading("Your draft playlist", class_name="home-lower-title")),
                                 rx.badge(UI.tracks.length().to_string(), " tracks"),
                                 justify="between", align="end", class_name="home-preview-head"),
                       rx.hstack(rx.foreach(UI.tags, lambda tag: rx.badge(tag)), class_name="home-preview-tags"),
                       rx.cond(UI.tracks.length() > 0,
                               rx.box(rx.box(rx.foreach(UI.tracks, track_row), class_name="track-list"),
                                      rx.hstack(rx.input(value=UI.playlist_name, on_change=UI.set_playlist_name,
                                                         placeholder="Playlist name"),
                                                rx.button("Create in Plex", on_click=UI.create_playlist,
                                                          disabled=UI.busy), class_name="home-create-row")),
                               rx.text("No tracks matched. Try a broader mood or loosen the filters.",
                                       class_name="home-empty-preview")),
                       class_name="home-preview"),
                rx.fragment()),
        rx.cond(UI.missing.length() > 0,
                rx.box(rx.heading("Scrobbled, but missing from your library", size="4"),
                       rx.foreach(UI.missing, lambda item: rx.text(item["artist"], " — ", item["title"])),
                       class_name="home-missing")),
        rx.box(rx.box(rx.text("YOUR COLLECTION, AT A GLANCE", class_name="home-stats-kicker"),
                      rx.heading("Every library has a pulse.", class_name="home-stats-title"),
                      rx.text("A few numbers behind the music you keep coming back to.",
                              class_name="home-stats-copy"),
                      rx.link("Explore the collection →", href="/stats", class_name="home-stats-link"),
                      class_name="home-stats-intro"),
               rx.box(home_stat(UI, "Tracks", "tracks", "ready to rediscover", "stat-mint"),
                      home_stat(UI, "Artists", "artists", "distinct voices", "stat-peach"),
                      home_stat(UI, "Listens", "plays", "moments remembered", "stat-gold"),
                      home_stat(UI, "Playlists", "playlists", "stories in order", "stat-blue"),
                      class_name="home-stats-grid"),
               class_name="home-stats-band"), show_intro=False)


