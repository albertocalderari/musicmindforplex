#!/usr/bin/env python3
"""Create a dedicated Plex token for MusicMind.

Why: a token copied from Plex Web belongs to that browser session, and
dies the moment you sign that browser out. This registers MusicMind as
its own device ("MusicMind" under plex.tv -> Authorized Devices), so
only removing *that* entry can revoke it.

Needs: plexapi and requests (both already required by MusicMind)

Usage:
    python -m musicmind.plex.auth           # prints the token for Settings
    python -m musicmind.plex.auth --write   # stores the token in MusicMind
"""

import logging
import argparse
import re
import sys
import uuid


_log = logging.getLogger(__name__)


APP_NAME = "MusicMind"

def verify(token, url):
    if not url:
        return None, "Set a Plex server URL in Settings to verify the token."
    try:
        import requests

        response = requests.get(
            url.rstrip("/") + "/library/sections",
            headers={"X-Plex-Token": token},
            timeout=8,
            allow_redirects=False,
        )
        if response.status_code == 200:
            return True, "Plex accepted the new token."
        return False, f"Plex answered HTTP {response.status_code}."
    except requests.RequestException:
        return None, "Plex was unreachable during verification."


def main():
    ap = argparse.ArgumentParser(
        description=f"Create a dedicated Plex token for {APP_NAME}."
    )
    ap.add_argument(
        "--write",
        action="store_true",
        help="store the token in MusicMind settings",
    )
    ap.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="seconds to wait for you to approve in the browser",
    )
    args = ap.parse_args()

    try:
        import plexapi
        from plexapi.myplex import MyPlexPinLogin
    except ImportError:
        _log.info(
            "plexapi isn't installed here. Try: sudo python3.12 -m pip install plexapi requests --break-system-packages"
        )
        return 1

    headers = dict(plexapi.BASE_HEADERS)
    headers.update(
        {
            "X-Plex-Product": APP_NAME,
            "X-Plex-Device-Name": APP_NAME,
            "X-Plex-Client-Identifier": f"{re.sub(r'[^a-z0-9]+', '-', APP_NAME.lower())}-{uuid.uuid4()}",
        }
    )
    login = MyPlexPinLogin(headers=headers, oauth=True)
    _log.info("\nOpen this link in any browser, sign in to Plex, and approve:\n")
    try:
        with open("/dev/tty", "w", encoding="utf-8") as terminal:
            terminal.write(f"{login.oauthUrl()}\n")
    except OSError:
        _log.error("Plex authorization requires an interactive terminal.")
        return 1
    _log.info(f"Waiting up to {args.timeout}s...")
    login.run(timeout=args.timeout)
    login.waitForLogin()
    token = login.token
    if not token:
        _log.info("\nNo approval received (expired or cancelled). Run it again.")
        return 1

    from musicmind.clients.database import Database
    from musicmind.config import build as build_settings, guard_legacy_database, load_bootstrap
    from musicmind.models.settings import SettingsError

    try:
        bootstrap = load_bootstrap()
        guard_legacy_database(bootstrap)
        settings = build_settings(Database(bootstrap.db_path), bootstrap)
        if args.write:
            settings.initialize()
            view = settings.view()
            url = view.values["PLEX_URL"]
        else:
            url = settings.runtime_for_existing_database().PLEX_URL

        ok, msg = verify(token, url)
        _log.info("\n" + msg)
        if ok is False:
            return 1
        if args.write:
            settings.update(view.revision, {}, {"PLEX_TOKEN": token})
            _log.info("Plex token saved.")
        else:
            try:
                with open("/dev/tty", "w", encoding="utf-8") as terminal:
                    terminal.write(f"\nEnter this token in MusicMind Settings:\n{token}\n")
            except OSError:
                _log.error("The terminal is unavailable. Run again with --write to save the token.")
                return 1
    except SettingsError as exc:
        _log.error(exc)
        return 1
    _log.info(
        f'\nIn Plex it appears as a device named "{APP_NAME}" -- don\'t remove that entry.'
    )
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
