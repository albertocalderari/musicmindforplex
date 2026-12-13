"""Reflex pages and stateless HTTP routes served by one backend."""

import asyncio
from contextlib import asynccontextmanager
from functools import partial

import reflex as rx
from reflex_components_radix.themes.base import Theme

from musicmind.config import load_bootstrap
from musicmind.main import Runtime, build as build_runtime
from musicmind_ui.http_api import build as build_http_api
from musicmind_ui.state import build as build_ui_state
from musicmind_ui.settings_state import build as build_settings_state
from musicmind_ui.views.settings import settings_page
from musicmind_ui.views import (
    admin_page,
    audit_page,
    gaps_page,
    guide_page,
    home,
    logs_page,
    query_page,
    stats_page,
    tests_page,
)


THEME_BOOTSTRAP = """
(() => {
    const root = document.documentElement;
    const applyTheme = (value) => {
        const valid = ['light', 'parchment', 'midnight', 'ocean', 'forest'];
        root.dataset.theme = valid.includes(value) ? value : 'light';
        root.style.colorScheme = root.dataset.theme === 'midnight' ? 'dark' : 'light';
    };
    try {
        applyTheme(localStorage.getItem('musicmind-theme'));
    } catch {
        applyTheme(null);
    }
    window.addEventListener('storage', (event) => {
        if (event.key === 'musicmind-theme' || event.key === null) applyTheme(event.newValue);
    });
    window.applyMusicMindTheme = applyTheme;
})();
"""

class MusicMindTheme(Theme):
    """Pass the selected appearance to Radix, including its portal context."""

    def _render(self, props=None):
        # Reflex normally delegates appearance to its independent light/dark picker.
        return super()._render(props).add_props(appearance=self.appearance)


def build(runtime: Runtime) -> rx.App:
    ui = build_ui_state(runtime.application, runtime.settings, runtime.jobs)
    settings = build_settings_state(runtime.settings, ui)
    appearance = rx.cond(ui.theme == "midnight", "dark", "light")
    theme = MusicMindTheme.create(
        appearance=appearance,
        accent_color=rx.match(ui.theme, ("parchment", "brown"), ("ocean", "blue"),
                              ("forest", "green"), ("midnight", "brown"), "blue"),
        gray_color=rx.match(ui.theme, ("parchment", "sand"), ("midnight", "sand"), "slate"),
        radius="large",
    )

    @asynccontextmanager
    async def initialize_database():
        await asyncio.to_thread(runtime.initialize_database)
        yield

    application = rx.App(
        api_transformer=build_http_api(runtime.application),
        toaster=rx.toast.provider(position="bottom-center", rich_colors=False, theme=appearance),
        stylesheets=["/reflex.css"],
        head_components=[rx.el.script(THEME_BOOTSTRAP)],
        extra_app_wraps={(20, "Theme"): lambda _stateful: theme},
    )
    application.register_lifespan_task(initialize_database)
    for page, route, on_load in [
        (home, "/", ui.home_load),
        (stats_page, "/stats", ui.stats_load),
        (admin_page, "/admin", ui.admin_load),
        (logs_page, "/logs", ui.logs_load),
        (query_page, "/db", None),
        (gaps_page, "/gaps", ui.gaps_load),
        (audit_page, "/playlist-audit", ui.playlists_load),
        (tests_page, "/tests", None),
        (guide_page, "/guide", ui.guide_load),
    ]:
        events = [ui.clear_message, ui.refresh_capabilities]
        if on_load:
            events.append(on_load)
        application.add_page(partial(page, ui), route=route, on_load=events)
    application.add_page(partial(settings_page, settings, ui), route="/settings",
                         on_load=[ui.clear_message, settings.load])
    return application


app = build(build_runtime(load_bootstrap()))
