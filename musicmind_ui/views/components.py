"""Shared navigation, layout, and playlist components."""

import reflex as rx


def nav(UI):
    links = [("Discover", "/"), ("Manage playlists", "/playlist-audit"), ("Collection", "/stats"), ("Gaps", "/gaps")]
    admin_groups = [
        ("WORKSPACE", [("settings", "Admin overview", "/admin"), ("brain", "Audio analysis", "/admin#synapse"),
                       ("sliders-horizontal", "Settings", "/settings")]),
        ("DIAGNOSTICS", [("database", "Database console", "/db"), ("flask-conical", "System tests", "/tests"), ("logs", "Logs", "/logs")]),
        ("HELP", [("book-open", "Guide", "/guide")]),
    ]
    return rx.box(
        rx.link("MUSICMIND / PLEX", href="/", class_name="nav-brand"),
        rx.hstack(
            *[rx.cond(UI.lastfm_available, rx.link(label, href=path, class_name="nav-link"), rx.fragment())
              if path == "/gaps" else rx.link(label, href=path, class_name="nav-link")
              for label, path in links],
            rx.menu.root(
                rx.menu.trigger(rx.button(
                    rx.icon("settings", size=16), "Admin", rx.icon("chevron-down", size=14),
                    variant="ghost",
                    class_name=rx.cond(
                        UI.router.url.path == "/settings",
                        "nav-admin-trigger settings-nav-active", "nav-admin-trigger",
                    ),
                )),
                rx.menu.content(
                    *[rx.fragment(rx.text(group, class_name="admin-menu-label"),
                                  *[rx.menu.item(
                                      rx.icon(icon, size=16), label, on_select=rx.redirect(path),
                                      aria_current=rx.cond(UI.router.url.path == path, "page", "false"),
                                  )
                                    for icon, label, path in entries])
                      for group, entries in admin_groups],
                    rx.cond(UI.auth_enabled, rx.menu.item(
                        rx.icon("users", size=16), "Plex users", on_select=rx.redirect("/admin/users"),
                    )),
                    class_name="nav-admin-menu", align="end", side_offset=8)),
            class_name="nav-links", wrap="wrap"),
        rx.hstack(
            rx.el.details(
                rx.el.summary(rx.icon("palette", size=17), rx.text("Appearance"),
                              rx.icon("chevron-down", size=14)),
                rx.box(rx.text("Make it yours", class_name="admin-palette-title"),
                       theme_selector(UI), class_name="admin-palette-content"),
                class_name="admin-palette nav-appearance"),
            # A native form lets the browser follow the logout redirect and discard Reflex state.
            rx.cond(UI.auth_enabled, rx.html(
                '<form action="/auth/logout" method="post">'
                '<button type="submit" class="nav-link nav-sign-out">Sign out</button></form>'
            )),
            class_name="nav-actions",
        ),
        class_name="site-nav",
    )


def theme_selector(UI):
    return rx.box(
        *[rx.button(
            rx.box(rx.box(), rx.box(), rx.box(), class_name=f"palette-preview preview-{name}"),
            rx.hstack(rx.text(label),
                      rx.cond(UI.theme == name, rx.icon("check", size=15), rx.fragment()),
                      justify="between", width="100%"),
            on_click=UI.set_theme(name), aria_label=f"{label} theme",
            aria_pressed=UI.theme == name,
            class_name=rx.cond(UI.theme == name, "palette-option is-selected", "palette-option"))
          for name, label in [("light", "Light"), ("parchment", "Parchment"),
                              ("midnight", "Midnight"), ("ocean", "Ocean"),
                              ("forest", "Forest")]],
        class_name="palette-options",
    )


def shell(UI, title: str, subtitle: str, *children, show_intro: bool = True):
    return rx.box(
        nav(UI),
        rx.el.div(class_name="track-preview-feedback", role="status", aria_live="polite",
                  custom_attrs={"data-preview-feedback": ""}),
        rx.cond(UI.message != "", rx.callout(UI.message, icon="info", class_name="notice")),
        *children,
        rx.text("MusicMind for Plex · Build ", UI.build_version, class_name="footer"),
        class_name=rx.match(UI.theme,
            ("midnight", "app-shell theme-midnight"),
            ("parchment", "app-shell theme-parchment"),
            ("ocean", "app-shell theme-ocean"),
            ("forest", "app-shell theme-forest"),
            "app-shell theme-light"),
    )


def panel(title: str, *children, class_name: str = "panel", icon: str | None = None):
    heading = rx.heading(title, size="4")
    if icon:
        heading = rx.hstack(rx.icon(icon, size=24), heading, class_name="panel-icon-heading")
    return rx.box(heading, *children, class_name=class_name)


def filter_input(UI, label: str, key: str, placeholder: str = ""):
    return rx.box(rx.text(label, class_name="field-label"),
                  rx.input(value=UI.filters.get(key, ""), placeholder=placeholder,
                           on_change=lambda value: UI.set_filter(key, value)), class_name="field")


def filter_select(UI, label: str, key: str, options):
    return rx.box(rx.text(label, class_name="field-label"),
                  rx.select(options, value=UI.filters.get(key, ""),
                            on_change=lambda value: UI.set_filter(key, value),
                            placeholder="Any"), class_name="field")


BUCKETS = ["New Wave / Post-Punk / Synth", "Psych / Art Rock / Experimental",
           "Classic / Garage / Alt / Punk Rock", "Soul / Funk / R&B", "Jazz",
           "World / Reggae / Latin / Afro", "Hip-Hop / Rap", "Pop",
           "Classical / Orchestral / Cinematic",
           "Folk / Singer-Songwriter / Acoustic / Blues",
           "Country / Americana / Bluegrass",
           "Electronic / House / Techno / Downtempo", "Gospel",
           "Chant / Choral / Sacred"]


def track_preview_button(rating_key, title):
    return rx.cond(rating_key != "", rx.el.button(
        rx.icon("play", size=16, aria_hidden=True),
        type="button", class_name="track-preview-button",
        aria_label="Preview " + title, aria_pressed=False, title="Play 20-second preview",
        custom_attrs={"data-preview-key": rating_key},
    ))


def track_row(track: dict):
    return rx.hstack(rx.box(rx.text(track["artist"], class_name="track-artist"),
                             rx.text(track["title"], class_name="track-title")),
                     rx.hstack(rx.cond(track.get("bpm") != None,
                                       rx.text(round(track.get("bpm").to(float)).to_string(), " BPM", class_name="track-bpm"),
                                       rx.fragment()),
                               rx.text(track.get("year", ""), class_name="track-meta"),
                               track_preview_button(track.get("rating_key", "").to(str), track["title"].to(str)),
                               class_name="track-facts"),
                     class_name="track-row", justify="between")


