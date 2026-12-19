"""Administrator controls for MusicMind access."""

import reflex as rx

from musicmind_ui.views.components import shell


def users_page(UI, State):
    def user_row(user):
        return rx.flex(
            rx.box(
                rx.text(user["username"], weight="bold", overflow_wrap="anywhere"),
                rx.text(user["email"], color_scheme="gray", size="2", overflow_wrap="anywhere"),
                rx.cond(~user["shared"], rx.text("Plex share unverified", size="2")),
                min_width="0",
            ),
            rx.flex(
                rx.hstack(
                    rx.switch(
                        checked=user["enabled"], aria_label=f"Enable MusicMind for {user['username']}",
                        disabled=(~user["editable"] | (~user["shared"] & ~user["enabled"])
                                  | (State.saving != "")),
                        on_change=lambda enabled: State.set_enabled(user["account_id"], enabled),
                    ),
                    rx.text("Enabled", size="2"),
                ),
                rx.cond(
                    State.owner,
                    rx.select(
                        ["member", "admin"], value=user["role"],
                        aria_label=f"Role for {user['username']}",
                        disabled=~user["shared"] | (State.saving != ""),
                        on_change=lambda role: State.set_role(user["account_id"], role),
                    ),
                    rx.text(user["role"], size="2"),
                ),
                rx.button(
                    "Save", variant="outline", aria_label=f"Save access for {user['username']}",
                    loading=State.saving == user["account_id"],
                    disabled=~user["editable"] | (~user["shared"] & user["enabled"]) | (State.saving != ""),
                    on_click=State.save(user["account_id"]),
                ),
                gap="3", wrap="wrap", align="center",
            ),
            justify="between", align="center", gap="4", wrap="wrap", class_name="track-row",
        )

    return shell(
        UI, "Plex users", "",
        rx.box(
            rx.heading("Plex users", as_="h1", class_name="page-heading"),
            rx.text("Choose who can sign in to MusicMind.", class_name="page-subtitle"),
            rx.text("Administrators can use the shared workspace and manage members. "
                    "Members can sign in to their account. Only the Plex owner can grant the administrator role.",
                    class_name="page-subtitle"),
            class_name="masthead",
        ),
        rx.cond(State.error != "", rx.callout(State.error, color_scheme="red", role="alert")),
        rx.cond(State.message != "", rx.callout(State.message, role="status")),
        rx.box(
            rx.cond(
                State.loading, rx.spinner(),
                rx.cond(
                    State.users.length() > 0,
                    rx.foreach(State.users, user_row),
                    rx.cond(State.roster_loaded, rx.text("No Plex accounts share this music library."),
                            rx.cond(State.error == "", rx.text("Waiting for the MusicMind connection…", role="status"))),
                ),
            ),
            class_name="plex-user-list",
        ),
        show_intro=False,
    )
