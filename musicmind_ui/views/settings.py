"""Installation settings page."""

import reflex as rx

from .components import shell


def _error(State, field):
    return rx.cond(
        State.errors.contains(field),
        rx.text(State.errors.get(field, ""), id=f"error-{field}", class_name="settings-error"),
        rx.fragment(),
    )


def _text(State, field, label, *, help_text="", placeholder="", type="text"):
    field_id = f"setting-{field}"
    return rx.box(
        rx.el.label(label, html_for=field_id, class_name="field-label"),
        rx.input(
            id=field_id, name=field, type=type, placeholder=placeholder, value=State.draft[field],
            on_change=lambda value: State.edit_text(field, value),
            aria_invalid=State.errors.contains(field),
            aria_describedby=f"help-{field} error-{field}" if help_text else f"error-{field}",
            class_name="settings-input",
        ),
        rx.text(help_text, id=f"help-{field}", class_name="settings-help") if help_text else rx.fragment(),
        _error(State, field),
    )


def _secret(State, field, label):
    field_id = f"setting-{field}"
    return rx.box(
        rx.el.label(label, html_for=field_id, class_name="field-label"),
        rx.hstack(
            rx.el.input(
                type="password", auto_complete="new-password", id=field_id, name=field,
                placeholder=rx.cond(State.configured[field], "Enter a replacement", ""),
                disabled=State.removals[field], aria_invalid=State.errors.contains(field),
                aria_describedby=f"help-{field} error-{field}", class_name="settings-input",
            ),
            rx.cond(
                State.configured[field],
                rx.button(
                    rx.cond(
                        State.removals[field], "Undo removal",
                        "Remove saved token" if field == "PLEX_TOKEN" else "Remove saved key",
                    ),
                    type="button", variant="outline", on_click=State.toggle_remove(field),
                    aria_label=f"Change removal status for {label}", class_name="settings-secondary",
                ),
                rx.fragment(),
            ),
            class_name="settings-secret-row",
        ),
        rx.text(
            rx.cond(
                State.removals[field],
                "This credential will be removed when you save.",
                rx.cond(State.configured[field], "Stored. Leave blank to keep it.", "Not set."),
            ),
            id=f"help-{field}", class_name="settings-help",
        ),
        _error(State, field),
    )


def _toggle(State, field, label):
    field_id = f"setting-{field}"
    return rx.hstack(
        rx.switch(id=field_id, name=field, checked=State.toggles[field],
                  on_change=lambda value: State.edit_toggle(field, value)),
        rx.el.label(label, html_for=field_id),
        _error(State, field),
        class_name="settings-switch",
    )


def _path_row(State, path, index):
    prefix_id = rx.Var.create("path-prefix-") + index.to_string()
    destination_id = rx.Var.create("path-destination-") + index.to_string()
    return rx.hstack(
        rx.box(
            rx.el.label("Plex path prefix", html_for=prefix_id, class_name="field-label"),
            rx.input(
                id=prefix_id, name=prefix_id, value=path["prefix"], placeholder="/volume1/music",
                on_change=lambda value: State.edit_path(index, "prefix", value), class_name="settings-input",
            ),
        ),
        rx.box(
            rx.el.label("Local destination", html_for=destination_id, class_name="field-label"),
            rx.input(
                id=destination_id, name=destination_id, value=path["destination"], placeholder="/music",
                on_change=lambda value: State.edit_path(index, "destination", value), class_name="settings-input",
            ),
        ),
        rx.button("Remove", type="button", variant="outline", on_click=State.remove_path(index),
                  aria_label="Remove path mapping " + (index + 1).to_string(), class_name="settings-secondary"),
        class_name="settings-path-row",
    )


def _section(title, description, *children):
    return rx.el.section(
        rx.heading(title, as_="h2", size="5"),
        rx.text(description, class_name="settings-help"),
        rx.box(*children, class_name="settings-controls"),
        class_name="settings-section",
    )


def _form(State):
    return rx.form(
        _section(
            "Plex", "Use the Plex address that MusicMind and its jobs can reach.",
            _text(State, "PLEX_URL", "Server URL", placeholder="http://plex.local:32400"),
            _text(State, "MUSIC_LIB", "Music library name"),
            _secret(State, "PLEX_TOKEN", "Plex token"),
        ),
        _section(
            "OpenAI", "The API key supports playlist generation and enrichment.",
            _secret(State, "OPENAI_KEY", "OpenAI API key"),
        ),
        _section(
            "Last.fm", "Turn off sync to pause manual and scheduled imports of plays and loved tracks.",
            _text(State, "LASTFM_USER", "Last.fm username"), _secret(State, "LASTFM_KEY", "Last.fm API key"),
            _toggle(State, "LASTFM_SYNC_ENABLED", "Enable Last.fm sync"),
            _toggle(State, "LASTFM_HOURLY_ENABLED", "Sync hourly when enabled"),
        ),
        _section(
            "For You", "Generate the daily playlist at the selected time in the chosen timezone.",
            _toggle(State, "FOR_YOU_ENABLED", "Enable scheduled For You generation"),
            _text(State, "FOR_YOU_TIME", "Daily generation time", type="time"),
            _text(State, "FOR_YOU_TIMEZONE", "Timezone", placeholder="Europe/London"),
            _text(State, "FOR_YOU_ACCOUNT_ID", "Plex account ID", help_text="The same account is used for Plex listening history."),
            _text(State, "FOR_YOU_MODEL", "OpenAI model"),
        ),
        _section(
            "Audio analysis", "When several mappings match a Plex path, MusicMind uses the longest prefix.",
            rx.box(
                rx.foreach(State.paths, lambda path, index: _path_row(State, path, index)),
                rx.button("Add path mapping", type="button", variant="outline", on_click=State.add_path,
                          disabled=State.paths.length() >= 100, class_name="settings-secondary"),
                _error(State, "PATH_MAP"),
                tab_index=-1, role="group", aria_label="Plex path mappings",
                aria_invalid=State.errors.contains("PATH_MAP"), aria_describedby="error-PATH_MAP",
                class_name="settings-mappings",
            ),
            _secret(State, "ACOUSTID_KEY", "AcoustID API key"),
            rx.text("AcoustID can match audio fingerprints to recordings.", class_name="settings-help"),
        ),
        rx.box(
            rx.cond(
                State.conflict,
                rx.box(
                    rx.text("Reloading discards your unsaved edits.", class_name="settings-help"),
                    rx.button("Reload saved settings", type="button", variant="outline", on_click=State.load,
                              class_name="settings-secondary"),
                ),
                rx.button(
                    rx.cond(State.saving, "Saving…", "Save settings"),
                    type="submit", disabled=State.saving, class_name="settings-primary",
                ),
            ),
            rx.text(State.message, role="status", aria_live="polite"),
            class_name="settings-actions",
        ),
        on_submit=State.save, id="installation-settings",
    )


def _plex_connection(State):
    return rx.cond(
        State.plex_owner,
        rx.box(
            rx.text(
                rx.cond(State.configured["PLEX_ACCOUNT_TOKEN"],
                        "Plex is connected for background jobs.",
                        "Connect Plex so background jobs can run after you sign out."),
                class_name="settings-help",
            ),
            rx.cond(
                State.configured["PLEX_ACCOUNT_TOKEN"],
                rx.html('<form action="/auth/connect" method="post">'
                        '<button type="submit" class="settings-secondary">Reconnect Plex</button></form>'),
                rx.html('<form action="/auth/connect" method="post">'
                        '<button type="submit" class="settings-secondary">Connect Plex</button></form>'),
            ),
            class_name="settings-section",
        ),
    )


def settings_page(State, UI):
    return shell(UI,
        "Settings", "",
        rx.el.main(
            rx.heading("Settings", as_="h1", class_name="admin-page-title"),
            rx.text("Connect your services and choose when MusicMind runs scheduled tasks."),
            rx.cond(
                State.loading, rx.text("Loading settings…", role="status"),
                rx.cond(
                    State.ready, rx.fragment(_plex_connection(State), _form(State)),
                    rx.box(
                        rx.text(State.message, role="status"),
                        rx.button("Retry", on_click=State.load, variant="outline", class_name="settings-secondary"),
                    ),
                ),
            ),
            class_name="settings-page",
        ),
    )
