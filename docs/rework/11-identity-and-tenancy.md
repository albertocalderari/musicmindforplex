# 11 · Plex sign-in and tenant isolation

MusicMind supports sign-in for the owner of a single Plex server and for shared-library members explicitly enabled by an administrator. Personal playlists, listening history and jobs require account isolation. Each Plex server will become a tenant when multiple servers are supported.

## 1. Sign in as the Plex server owner

MusicMind sends the browser to Plex's hosted sign-in. On return, it checks the one-time PIN with Plex, verifies the account, and requires Plex to list the configured server as a resource owned by that account. MusicMind issues its own revocable session. Ordinary sign-in discards the Plex token after verification. The owner can separately authorize unattended work from Settings. [Plex hosted authentication](https://developer.plex.tv/pms/#section/API-Info/Authenticating-with-Plex) · [Plex resource ownership fields](https://python-plexapi.readthedocs.io/en/latest/modules/myplex.html#plexapi.myplex.MyPlexResource)

The same session protects the web UI, API, downloads and Reflex events. The browser must use HTTPS, and Plex callbacks are tied to the browser that started sign-in. An expired or revoked session also loses access on an open event connection. The web process creates additive SQLite auth tables. Each account is keyed by Plex server and account ID. New sign-ins store the email and Plex username returned by Plex and update them if they change. Existing owner sessions are linked to accounts on upgrade. Their email and username are filled in the next time the owner signs in. Worker pods and the dispatcher use their existing configuration.

### Configuration

Set `MUSICMIND_PLEX_AUTH_ORIGIN` to the browser-facing HTTPS origin of MusicMind, with no path. With sign-in disabled, the installation continues to use its existing ingress authentication.

MusicMind stores the Plex server ID in SQLite. On upgrade it reuses the server ID from existing accounts for a single-server installation. With a fresh database it queries the Plex server configured in Settings using the saved Plex token. Configure that connection before enabling sign-in. Container installs can seed it through the existing Plex URL and token inputs. Once the binding is saved, subsequent starts reuse it. Older installations that still pass `MUSICMIND_PLEX_AUTH_SERVER_ID` can remove the variable after upgrade.

Keep ingress Basic Auth for the staging pilot and exclude the callback query from access logs. Check supported API clients before removing Basic Auth.

### Connect Plex for background jobs

As the verified owner, open **Settings → Connect Plex** and approve access with the same Plex account. MusicMind verifies the selected server and stores separate encrypted credentials for Plex account lookups and media-server jobs. With no saved server URL, it uses an HTTPS address advertised by Plex. If an existing URL is saved, it must match an address advertised by that server.

Workers continue using the saved media-server credential after browser sign-out. Use **Reconnect Plex** if Plex revokes the credential. Removing the saved Plex token clears both linked credentials.

### Test locally

Run `uv run pytest -q tests/test_plex_auth.py` for the simulated Plex exchange and checks against the actual MusicMind API and Reflex transport. The test suite needs neither a Plex account nor a running media server.

For a browser test with your Plex owner account, start a local test instance with a fresh database. Set `PLEX_URL` and supply `PLEX_TOKEN` securely in the shell before importing Settings.

```sh
export MUSICMIND_DB_PATH="$(mktemp -d)/musicmind.db"
uv run musicmind settings import --if-empty
export MUSICMIND_PLEX_AUTH_ORIGIN='https://localhost'
export REFLEX_API_URL="$MUSICMIND_PLEX_AUTH_ORIGIN"
uv run reflex export --no-zip --no-ssr
uv run musicmind serve --production --host 127.0.0.1 --port 8787
```

Serve the app over HTTPS on port 443 so the UI and Reflex events share the same origin. With Caddy, run the following Caddyfile in a separate terminal and trust its local certificate authority in the test browser. [Caddy local TLS](https://caddyserver.com/docs/caddyfile/directives/tls) · [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

```caddyfile
localhost {
    bind 127.0.0.1 ::1
    tls internal
    reverse_proxy 127.0.0.1:8787
}
```

Open `https://localhost` and choose **Sign in with Plex**. Sign in as the owner and open Settings. Use **Sign out** in the header, then reopen Settings. A signed-out API request should return 401. A shared Plex account needs to be enabled under **Admin → Plex users** before it can sign in.

## 2. Manage shared-library members

Open **Admin → Plex users** to see Plex accounts with an accepted share for the music library configured in Settings. MusicMind uses the Plex owner’s linked account credential, or the existing manually configured token, to verify the roster. Pick a role, set **Enabled**, and save each account. Disabling an account or changing its role revokes its existing MusicMind sessions.

| Role | Access |
| --- | --- |
| Owner | Plex server owner. Uses the shared workspace and can enable or disable accounts and assign Admin and Member roles. |
| Admin | Uses the shared workspace, including Settings and jobs. Can manage members. |
| Member | Can sign in and manage their session. Personal playlist, history and For You features depend on the isolation work below. |

Regular Plex users sign in directly with their own Plex accounts. For Plex Home, sign in through Plex as the Home owner, then choose an enabled profile in MusicMind. Plex verifies the selected profile and any required PIN. Managed profiles use their Plex display name and can appear without an email address. Connect Plex in Settings first and give the profile access to the configured music library in Plex, then enable it under **Admin → Plex users**. [Plex Home switching](https://support.plex.tv/articles/204232453-fast-user-switching/)

## 3. Scope user and server data

The catalogue continues to store one row per track. The private `account_tracks` view links each account to shared catalogue tracks it has played, with counts and last-played times derived from the account’s imported Plex events. The join uses Plex server and account identity. It does not copy catalogue rows, use the owner’s global play count, or establish playback permission for unplayed tracks.

- Pass the verified tenant and actor explicitly to application operations. Scope catalogue, integration settings and maintenance jobs by tenant. Scope playlists, drafts, listening history, personal integrations and For You runs by tenant and user.
- Migrate existing data to the first tenant and assign personal data only when ownership can be established. Scope scheduled job claims by server and account so one user's completion cannot suppress another's run.
- Test reads and writes across two users and two servers, including downloads, caches, logs and direct API or Reflex calls that supply another user's IDs. Enable multiple-server onboarding after these checks pass.

A general-purpose OIDC provider can be added later as a separate identity adapter if it becomes useful. The Plex owner pilot needs no OIDC provider.

## Database upgrade and legacy ratings

For Helm deployments, use the [release migration settings](../../deploy/README.md#account-migrations).

Take a consistent SQLite backup before upgrading. Use SQLite's backup command for a running database and retain the external Settings key with the backup. All commands below operate on the database selected by `MUSICMIND_DB_PATH`.

```sh
uv run musicmind db migrate-accounts --schema-only --dry-run
uv run musicmind db migrate-accounts --schema-only
```

The schema step installs the accounts and grants tables, links existing owner sessions, and updates the `account_tracks` view. It is safe to repeat. It does not copy tracks or backfill ratings.

Sign in to MusicMind as the Plex server owner. Then explicitly select the server and verified Plex owner account for the legacy ratings. The IDs are the server's `machineIdentifier` and the owner's Plex account ID, corresponding to the `server_id` and `plex_account_id` columns in `auth_accounts`. For an existing database, confirm that the catalogue was imported with that owner's Plex credentials.

```sh
uv run musicmind db migrate-accounts --server-id "$PLEX_SERVER_ID" --owner-plex-id "$PLEX_OWNER_ID" --dry-run
uv run musicmind db migrate-accounts --server-id "$PLEX_SERVER_ID" --owner-plex-id "$PLEX_OWNER_ID"
```

The commands use Alembic under the hood. You can also run the revisions directly from the repository root.

```sh
uv run alembic upgrade accounts_01
uv run alembic -x server_id="$PLEX_SERVER_ID" -x owner_plex_id="$PLEX_OWNER_ID" upgrade accounts_02
uv run alembic current
```

`accounts_01` is safe to apply before signing in. `accounts_02` requires the verified owner and the explicit IDs. Restore the SQLite backup if you need to roll back these revisions.

The backfill copies valid legacy ratings on Plex's 0–10 scale to `account_track_ratings`. Unrated tracks have no rating entry. The migration keeps newer account ratings, records completion for the verified owner, and refuses to assign ratings when the owner is ambiguous or the database includes history from another server. It preserves the original catalogue and legacy rating values for current workflows. Account ratings appear in `account_tracks` even for tracks the user has never played. Ongoing sync of member ratings from Plex is separate from the migration.
