# 🎵 MusicMind for Plex

_formerly Plex Music Brain_

![MusicMind for Plex — Dig into your stacks.](assets/og-image.jpg)

> **⚠️ Upgrading from v2? You must run a migration script before starting v3, or the app will refuse to start against your existing database rather than risk creating an empty one by mistake. See [Upgrading from v2](#upgrading-from-v2) below.**

> **Latest release: 3.1.1** — fixes country features for users updating code without reinstalling dependencies. See [Upgrading to 3.1](#upgrading-to-31) for the `pycountry` dependency. Full details in [CHANGELOG.md](CHANGELOG.md).

> The AI-enhanced music companion Plex should have built.

[![Support MusicMind](https://img.shields.io/badge/%E2%9D%A4%EF%B8%8F_Support-MusicMind-c56fa4?style=for-the-badge)](https://www.paypal.com/ncp/payment/THHJJDVQRH366)

MusicMind for Plex connects your Plex music library to real audio analysis (Essentia), MusicBrainz, OpenAI, and Last.fm to generate intelligent playlists, measure the actual musical properties of your files, enrich your library with specific genre tags, analyze your listening history, and surface gaps in your collection.

Type "late night psychedelic soul" and get a playlist. Ask for an upbeat running mix around 170 BPM — measured from the audio, not guessed. Find out you have scrobbled Stereolab 247 times but don't own a single album. It all runs on your NAS — no subscriptions, no cloud audio processing, your data stays yours.

---

## What it does

- **For You** — 30 personal song recommendations, checked for refresh in the same Plex playlist daily at the time configured in Settings. Combines listening history, listening anniversaries, today's date, historical events, and current news.
- Natural language playlists — "quiet and watery", "garagy grungy rock", "sunny day driving with the windows down". OpenAI expands your prompt into specific music tags and scores your library against them.
- **Synapse — real audio analysis.** Measures tempo (BPM), musical key, and danceability from the actual audio of every track using Essentia, the open-source audio analysis library from the Music Technology Group at Universitat Pompeu Fabra. Deterministic signal processing on your own hardware — no cloud, no guessing. Resumable background runs with time estimates measured on your machine.
- **BPM and Danceability filters** on the playlist generator — powered by Synapse's measured data.
- **DJ-ify** — deterministic tempo-arc sequencing that reorders every generated playlist for flow using measured BPM and key.
- **Last.fm date search** — `lastfm:` prompts plus an **On This Day** picker that rebuilds what you were listening to on any date in your scrobble history.
- **The Collection** — a stats dashboard for your library and listening history: by era, by country, top artists, top genres, listening history by year.
- AI genre enrichment — your entire library gets tagged with specific subgenres (shoegaze, dance-punk, balearic, cosmic disco, etc). Tags are stored in the MusicMind database and power the playlist generator. **Plex is not touched.** Optionally, you can write these tags back into Plex to enrich the Plexamp genre browser — entirely optional and fully revertable.
- MusicBrainz artist enrichment — artist country, type, and metadata from the open MusicBrainz database, with an OpenAI fallback for artists it can't confidently match.
- Last.fm integration — your scrobble history drives real play counts, listening patterns, and loved track ratings. Plex play counts are unreliable; Last.fm is not.
- Listening context playlists — "Your Afternoon" (what you actually play 1-5pm), "Weekend Flow", and "Often Together" (tracks that appear in the same listening session, cross-artist, album pairs excluded).
- Library gap analysis — artists you have scrobbled 50+ times that are not in your library, categorized into Worth Acquiring, Classical, Ambient/Meditation, and Unknown.
- Compilation enrichment — recovers real artist names from ID3 tags for "Various Artists" tracks. 30% of most libraries are compilations; now they are first-class citizens.
- Metadata filters — filter by gender, country, era, genre, year, play count, rating, instrumental-only. "Female artists from Brazil in the 70s" is a valid query. The Country dropdown is built from your own data, with ISO codes and spelling variants folded into one entry per country.
- Genre buckets — narrow a playlist to a family of genres (Jazz, Soul / Funk / R&B, World / Reggae / Latin / Afro, Electronic, Classical, and more, including the new Chant / Choral / Sacred).
- Admin panel — one-click Full Sync pipeline: Plex scan, ingest, Last.fm, AI tag new tracks, plus Synapse analysis controls and a Resync Item tool for re-pulling one artist/album's metadata after you fix it in Plex. Live streaming output.
- DB query console — run any SELECT query against your music database directly from the browser.

---

## Daily For You playlist

The [Kubernetes dispatcher](deploy/README.md) checks **For You** at
**00:00 Europe/London**, including daylight-saving changes. After downtime it
checks the current day. MusicMind updates the existing playlist in place so
Plexamp favourites keep working.

A play of any current track by the selected Plex account defers the refresh
for that day. Plays elsewhere in Plex can count. MusicMind checks before
selection and again before publication. A retry respects the same day's skip.
Only a new play can defer another day. Unavailable history blocks replacement.
If a completed mix is missing or out of order, a manual rerun restores the
saved picks if listening checks permit it.

Picks use your library, ratings, and imported Plex, Last.fm, and iTunes listening
history, including listening anniversaries. MusicMind refreshes Plex history for
the selected account hourly. Last.fm automatically syncs hourly when its API key and username are configured. Import updated
iTunes exports to include new listening from that source. "Past events" means
historical events on this calendar date, alongside your listening anniversaries.
[BBC News headlines](https://feeds.bbci.co.uk/news/rss.xml) and
[Wikipedia's On This Day events](https://www.mediawiki.org/wiki/Wikifeeds/en)
provide current and historical context. OpenAI selects from eligible songs you
already own; the playlist description includes reasons and source links.
Candidate metadata and a summary of your listening taste are sent to your
configured OpenAI account, using its normal API billing.

Songs from yesterday are excluded, and songs picked in the last 30 days are
excluded whenever enough others remain. Smaller libraries reuse older picks
first. You need at least 60 distinct songs to supply 30 different songs on
consecutive days. Alternate copies of the same artist/title count as one song.
If fewer than 30 eligible songs are available or Plex fails, the previous
playlist stays available and the scheduler retries every five minutes. Failed
publication retries the saved picks; restarting does not generate extra daily
recommendations. Missing feeds or an unavailable AI service fall back to
personal listening picks, clearly labelled in the playlist description.
Contextual selections use strict Structured Outputs for exactly 30 entries
drawn from the supplied track IDs and source URLs. Temporary OpenAI connection,
timeout, rate-limit, and server errors get up to three attempts with backoff;
invalid credentials, invalid requests, and exhausted quota fail immediately.
If song or citation validation fails, one corrective generation is attempted.
Specific validation codes and safe error details are logged and saved in the
daily record's `selection_errors`, without retaining raw model responses or
credentials. Completed daily playlists are not regenerated by retries.

Defaults on the **Settings** page are shown below.

```python
FOR_YOU_ENABLED = True
FOR_YOU_TIMEZONE = "Europe/London"
FOR_YOU_TIME = "00:00"
FOR_YOU_ACCOUNT_ID = 1  # Plex server owner; use your local account ID
FOR_YOU_MODEL = "gpt-6-luna"
```

OpenAI requests use the Responses API with low reasoning effort. Existing For You
settings with the old `gpt-4o-mini` default resolve to `gpt-6-luna`. A custom
For You model must support the Responses API, low reasoning, and structured output.

The Plex token determines whose playlist is created. Use a token belonging to
the intended listener and set the matching local account ID for Plex history.

To preview or run today's picks manually:

```bash
uv run musicmind for-you --dry-run
uv run musicmind for-you
```

## Background work and settings

Admin actions and schedules use one Kubernetes Job per execution. A group or
Full Sync runs its stages in a single worker pod. The worker sends logs to
SQLite. Every job log read and write removes entries older than seven days.
Query history and daily recommendations are separate. The dispatcher retries
failed Last.fm and For You checks after five minutes. Manage scheduling in
[Settings](http://localhost:8787/settings). Local installations can run the
CLI directly. Automatic schedules and Admin job submission require the
[Kubernetes runtime](deploy/README.md).

The backend uses Reflex and FastAPI. See the [versioned REST API](docs/api.md) for HTTP examples and migration notes. See the [architecture](docs/architecture.md)
and [work files](docs/rework/README.md) for responsibilities and verification.

## Requirements

- Synology NAS (tested on DS920+, DSM 7.x) or any Linux box running Plex
- Python 3.14 (Essentia wheels used by Synapse are currently built for Python 3.14)
- Plex Media Server
- OpenAI API key (see [OpenAI pricing](https://openai.com/pricing) for current rates)
- Last.fm account + free API key
- Essentia (for Synapse audio analysis) — included in the `slim` install option below
- PM2 (for running the web app as a service)

---

## Docker / Portainer

Prefer not to install Python dependencies directly on your NAS? See
**[DOCKER.md](DOCKER.md)** for a Docker/Portainer install — two
variants (slim / full), no manual `pip install` step. The Quick
Start below is for a direct, native install instead.

---

## Quick Start

Run `make run` and open **Settings** to configure your integrations. Bind the
service only on a trusted network behind authentication. To import a legacy
configuration once, run `uv run musicmind settings import --legacy-file config.py`.
Set `MUSICMIND_DB_PATH` to the existing SQLite file first if it is outside the
working directory. Back up the settings key with the database.
The install includes TensorFlow-backed voice/instrumental detection.
The Makefile requires `uv` and uses the Python version in `.python-version`.
On Apple Silicon it selects the native `~/.local/bin/uv` when present.

For local voice/instrumental analysis, place Essentia's model in `models/`:

```bash
mkdir -p models
curl -fL https://essentia.upf.edu/models/classifiers/voice_instrumental/voice_instrumental-musicnn-msd-1.pb -o models/voice_instrumental-musicnn-msd-1.pb
```

Model files are ignored by Git. The full Docker variant downloads this model
into its persistent model volume. If Plex reports paths from another machine,
configure path mappings in Settings so audio analysis can open the local files.

The installable `musicmind_cli` package provides a `musicmind` command.
Run these commands from the project root.

```bash
uv run musicmind db init   # create all database tables without contacting Plex
uv run musicmind ingest    # import your Plex music library
uv run musicmind serve     # start with auto reload on port 8787
uv run musicmind serve --production  # fixed production build
```

The web interface is built with Reflex and needs Node.js 22.22 or newer and npm
on the machine running it. `musicmind serve` starts Reflex development mode with
frontend hot reload at port 8787 and the backend at port 8788. Frontend changes
appear in the open browser automatically. Use `--production` for the single-port
fixed build used by Docker.

The database command is safe to repeat: it adds missing tables and columns
without importing data.

1. Install dependencies

   ```bash
   sudo python3.14 -m pip install '.[slim]' --break-system-packages
   ```

   Run this from the cloned MusicMind directory. Use `'.[full]'` for
   TensorFlow-backed voice/instrumental detection. Both options and the
   shared dependencies are defined in `pyproject.toml`.

2. Configure

   ```bash
   python3.14 -m musicmind_cli serve
   # Open /settings and save your integration details before importing music.
   ```

3. Initial setup (run once, in order — each is its own command)

   ```bash
   python3.14 -m musicmind.ingest
   ```

   ```bash
   python3.14 -m musicmind.plex.tag_tracks
   ```

   ```bash
   python3.14 -m musicmind.enrichment.mb_enrich_artists
   ```

   ```bash
   python3.14 -m musicmind.enrichment.enrich_artists
   ```

   ```bash
   sudo python3.14 -m musicmind.enrichment.enrich_compilations
   ```

   ```bash
   python3.14 -m musicmind.lastfm.sync
   ```

   ```bash
   python3.14 -m musicmind.lastfm.gaps
   ```

   ```bash
   python3.14 -m musicmind.analysis.listening_context
   ```

   Synapse audio analysis (BPM / key / danceability) — start with an estimate:

   ```bash
   python3.14 -m musicmind.analysis.synapse_analyze --estimate
   ```

   ```bash
   python3.14 -m musicmind.analysis.synapse_analyze
   ```

   (or run Synapse from the admin page instead of the command line)

   Optional — writes AI genres back into Plex (Plexamp genre browser).
   Skip this block entirely if you don't want to modify your Plex metadata:

   ```bash
   sudo python3.14 -m musicmind.plex.write_genres_to_plex --test  # preview only, nothing written
   ```

   ```bash
   sudo python3.14 -m musicmind.plex.write_genres_to_plex --run    # actually writes to Plex
   ```

   ```bash
   sudo python3.14 -m musicmind.plex.write_genres_to_plex --revert  # to undo
   ```

4. Start the web app

   ```bash
   cd ~/musicmind
   sudo pm2 start .venv/bin/python --name "musicmind" -- -m musicmind_cli serve
   sudo pm2 save
   ```

   **Viewing logs**

   ```bash
   pm2 logs musicmind                          # live, everything the app outputs
   tail -f ~/.pm2/logs/musicmind-out.log        # same thing, direct file
   tail -f ~/.pm2/logs/musicmind-error.log      # errors only
   ```

   ```bash
   tail -f ~/musicmind/fullsync_live.log        # just the current Full Sync run —
                                                 # survives a dropped connection, so
                                                 # this keeps updating even if the
                                                 # admin page loses its connection
   ```

5. Open in browser

   ```
   http://YOUR_NAS_IP:8787
   ```

---

## Upgrading from v2

**Run this once, before starting v3, if you have an existing v2
install.** v3 renamed the default database filename
(`plex_music_brain.db` → `musicmind.db`) — your existing `config.py`
and database file still use the old name until you migrate them.

```bash
python3.14 -m musicmind.migrations.migrate_v2_to_v3
```

This renames your real database file, updates `DB_PATH` in
`config.py`, and backs up `config.py` first. Safe to run more than
once — if it detects you're already migrated, it exits immediately
with no changes.

**If you skip this:** the app won't silently create a fresh, empty
database in place of your real one. It'll refuse to start and print
a message pointing you back to this script — your existing library
data (tags, listening history, enrichment) is never at risk, it just
won't be usable until the migration runs.

Fresh installs (native or Docker) never hit this — it's specifically
for existing installs upgrading in place.

---

## Upgrading to 3.1

Already running 3.0? If you installed with `git clone`, from your
MusicMind folder:

```bash
git pull
python3.14 -m pip install pycountry
pm2 restart musicmind
```

(Or use **Update Now** on the app's Update page, then install
`pycountry` and restart.) 3.1 adds one new dependency, `pycountry`,
used for the country filter. Docker users: rebuild the image instead.
There is no database migration — your data is untouched. Note that
DJ-ify is now always on; the on/off toggle is gone.

---

## Works with the rest of the family

MusicMind is the local music-intelligence database behind the rest of the
Verbena Projects Plex tools. Each of them works fine without it, and each
only ever opens `musicmind.db` read-only. Point its `MUSICMIND_DB_PATH`
setting at your database and they get faster, more complete search, mood
and genre data, and better radio:

- **[MusicLounge Player for Plex](https://github.com/earthmonkey419/musicloungeplayerforplex)**
  (the recommended MusicLounge app): search, mood and genre browsing, and
  radio stations
- **[MusicLounge Jukebox (Lite) for Plex](https://github.com/earthmonkey419/musiclounge)**:
  search and mood buckets
- **[RiderMusic Jukebox for Plex](https://github.com/earthmonkey419/ridermusic)**:
  search, mood buckets, and radio auto-fill

---

## Getting your Plex token

Give MusicMind its own token rather than copying one out of Plex Web
(a browser-session token stops working the moment you sign that
browser out of Plex, taking MusicMind with it):

1. From the MusicMind folder, run `python3.14 -m musicmind.plex.auth`
   (needs `plexapi` and `requests`, which MusicMind already installs)
2. Open the link shown in your interactive terminal, sign in to Plex, and approve.
3. Save the token in Settings, or use `python3.14 -m musicmind.plex.auth --write`
   to store it in the encrypted settings record.
4. Restart: `sudo pm2 restart musicmind` (Docker: put it in your
   `PLEX_TOKEN` variable and recreate the container)

It shows up in Plex under Authorized Devices as "MusicMind" -- don't
remove that entry. (Prefer the manual way? Play any item in Plex,
click ... -> Get Info -> View XML, and copy the X-Plex-Token value
from the URL.)

---

## Cost

OpenAI API costs are low. In real day-to-day use — including frequent testing and re-tagging — ongoing costs run around $0.50/month. Initial tagging of a full library is a one-time cost that scales with library size, since every track gets tagged once; check your OpenAI usage dashboard after your first tagging run for your own real number. Synapse audio analysis, MusicBrainz enrichment, and Last.fm are completely free and run locally. See [OpenAI pricing](https://openai.com/pricing) for current rates.

---

## Project Structure

| Path                    | Purpose                                                    |
| ----------------------- | ---------------------------------------------------------- |
| `config.example.py`     | Legacy settings import example             |
| `musicmind/application/playlist.py`    | Prompt expansion, search, and playlist creation            |
| `musicmind/application/ingest.py`   | Plex library ingest                                        |
| `musicmind/analysis/`   | Fingerprints, Synapse audio analysis, context, and reports |
| `musicmind/enrichment/` | Artist, recording, and compilation enrichment              |
| `musicmind/lastfm/`     | Scrobble sync and gap analysis                             |
| `musicmind/plex/`       | Plex tagging, playlists, genres, and authentication        |
| `musicmind/db/`         | Database maintenance commands                              |
| `musicmind/migrations/` | Database migrations                                        |
| `musicmind_ui/`         | Reflex pages, state, and durable job launcher               |
| `musicmind_ui/http_api.py` | Stateless FastAPI routes                |

Run commands from the repository root with `python3.14 -m musicmind.<module>`.

---

## Full Documentation

See USER-MANUAL.md for complete documentation including all script flags, database schema, Task Scheduler setup, known issues, and PM2 reference. See CHANGELOG.md for release history.

---

## Roadmap

Planned for v4, roughly in this order (nothing here is promised
for a date):

- Pipeline controls — a clean Stop button for running admin jobs, and a lock so a restart can't interrupt a Full Sync mid-run
- Date-range playlists — "what I added in the summer of 2019", combinable with mood and genre filters
- MusicBrainz artist aliases — so Mos Def and Yasiin Bey count as the same artist in gap analysis
- Thematic relevance — an AI pass so "breakup songs" returns songs _about_ breakups, not just songs that sound sad
- Tracklist import — paste in an `Artist - Title` list and match it against your library
- Ollama support for local AI tagging (no OpenAI cost), as an opt-in beta

Further out:

- Duplicate detection — a report grouping tracks by acoustic fingerprint (fingerprinting itself and "Various Artists" artist resolution are already shipped; this specific report is the remaining piece)
- Rediscovery playlist — tracks you loved but have not played in 2+ years
- Mobile-optimized UI

---

## License

MIT — see LICENSE

Built by @earthmonkey419 (https://github.com/earthmonkey419)
https://github.com/earthmonkey419/musicmindforplex
