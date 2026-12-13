"""Reflex pages and stateless HTTP routes served by one backend."""

import asyncio
from contextlib import asynccontextmanager

import reflex as rx

from musicmind.config import load_bootstrap
from musicmind.main import build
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


runtime = build(load_bootstrap())
UI = build_ui_state(runtime.application, runtime.settings, runtime.jobs)
settings_state = build_settings_state(runtime.settings)
api = build_http_api(runtime.application)


@asynccontextmanager
async def initialize_database():
    await asyncio.to_thread(runtime.initialize_database)
    yield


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

app = rx.App(
    api_transformer=api,
    toaster=rx.toast.provider(position="bottom-center", rich_colors=False,
                              theme=rx.cond(UI.theme == "midnight", "dark", "light")),
    stylesheets=["/reflex.css"],
    head_components=[rx.el.script(THEME_BOOTSTRAP)],
)
app.register_lifespan_task(initialize_database)
for page, route, on_load in [
    (home, "/", UI.home_load),
    (stats_page, "/stats", UI.stats_load),
    (admin_page, "/admin", UI.admin_load),
    (logs_page, "/logs", UI.logs_load),
    (query_page, "/db", None),
    (gaps_page, "/gaps", UI.gaps_load),
    (audit_page, "/playlist-audit", UI.playlists_load),
    (tests_page, "/tests", None),
    (guide_page, "/guide", UI.guide_load),
    (settings_page, "/settings", settings_state.load),
]:
    app.add_page(page, route=route,
                 on_load=[UI.clear_message, UI.refresh_capabilities, on_load] if on_load
                 else [UI.clear_message, UI.refresh_capabilities])
