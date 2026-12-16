# Legacy import example. For new setups, use the Settings page.
# Import once with musicmind settings import --legacy-file config.py.
# Never commit config.py to git — it contains your credentials.

import os

# Base directory — all paths derived from here
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Database
DB_PATH = os.path.join(BASE_DIR, "musicmind.db")

# Plex
PLEX_URL = "http://YOUR_NAS_IP:32400"  # e.g. http://10.0.0.251:32400
PLEX_TOKEN = "YOUR_PLEX_TOKEN"  # run: python3.14 -m musicmind.plex.auth --write
MUSIC_LIB = "Music"  # your Plex music library name

# OpenAI
OPENAI_KEY = "YOUR_OPENAI_API_KEY"  # sk-proj-...

# Last.fm (optional — leave blank to disable Last.fm features)
# Get a free API key at https://www.last.fm/api/account/create
LASTFM_KEY = ""  # from last.fm/api — leave blank to disable
LASTFM_USER = ""  # your last.fm username — leave blank to disable
LASTFM_HOURLY_ENABLED = True  # automatic sync at startup and on the hour

# Daily 30-song "For You" playlist (runs while the web server is running).
# These settings can also be overridden with environment variables.
FOR_YOU_ENABLED = True
FOR_YOU_TIMEZONE = "Europe/London"
FOR_YOU_TIME = "00:00"  # Daily generation time in the configured timezone
FOR_YOU_ACCOUNT_ID = 1  # Plex local account ID; 1 is the server owner
FOR_YOU_MODEL = "gpt-4o-mini"

# Optional: translate Plex-reported file paths to local paths.
# Needed when Plex runs on a different OS or machine than MusicMind
# (e.g. Plex on Windows + MusicMind in WSL or Docker).
# Longest matching prefix wins; backslashes become forward slashes.
# Example — Plex on Windows sees J:\Music, MusicMind in WSL sees /mnt/j/Music:
# PATH_MAP = {
#     "J:\\Music": "/mnt/j/Music",
# }
PATH_MAP = {}

# Internal flag — distinguishes the maintainer's own production instance
# (enables extra update-page controls). Leave as False.
IS_MASTER = False
