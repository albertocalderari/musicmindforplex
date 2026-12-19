"""Command-line entry point for local MusicMind tasks."""

import logging
import argparse
import os
import shutil
import sys
from pathlib import Path

from musicmind.clients.database import Database
from musicmind.config import build as build_settings, guard_legacy_database, load_bootstrap


_log = logging.getLogger(__name__)


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    package_root = Path(__file__).resolve().parent.parent
    config_root = Path.cwd() if (Path.cwd() / "rxconfig.py").is_file() else package_root

    parser = argparse.ArgumentParser(prog="musicmind")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="start the web server")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8787)
    serve.add_argument("--production", action="store_true",
                       help="serve a fixed production build without auto reload")

    database = commands.add_parser("db", help="database commands")
    database_commands = database.add_subparsers(dest="db_command", required=True)
    database_commands.add_parser("init", help="create or update the local schema")
    migrate_accounts = database_commands.add_parser(
        "migrate-accounts", help="install the account schema and move legacy ratings to the verified Plex owner",
    )
    migrate_accounts.add_argument("--server-id", help="Plex server machine identifier")
    migrate_accounts.add_argument("--owner-plex-id", help="verified Plex owner account ID")
    migrate_accounts.add_argument("--schema-only", action="store_true", help="prepare the account schema without backfilling ratings")
    migrate_accounts.add_argument("--dry-run", action="store_true", help="check the migration without changing the database")

    settings = commands.add_parser("settings", help="manage installation settings")
    settings_commands = settings.add_subparsers(dest="settings_command", required=True)
    settings_import = settings_commands.add_parser("import", help="seed settings from legacy configuration")
    settings_import.add_argument("--legacy-file", type=Path, help="trusted legacy config.py (defaults to environment)")
    settings_import.add_argument("--check", action="store_true", help="validate without writing")
    settings_import.add_argument("--if-empty", action="store_true", help="skip an already configured database")

    commands.add_parser("ingest", help="import tracks from Plex")

    for_you = commands.add_parser("for-you", help="generate today's 30-song For You playlist")
    for_you.add_argument("--dry-run", action="store_true", help="preview without changing Plex or saving picks")

    args = parser.parse_args(argv)
    if (args.command in {"ingest", "for-you"} and not getattr(args, "dry_run", False)
            and (os.environ.get("MUSICMIND_K8S_TEMPLATE_FILE") or os.environ.get("MUSICMIND_K8S_TEMPLATE"))):
        from musicmind.job_runtime import build_runtime, build_service

        db, settings_service = build_runtime(load_bootstrap())
        result = build_service(db, settings_service).start(args.command.replace("-", "_"))
        _log.info(f"{args.command} · {result['execution_id']} · {result['status']}")
        return
    if args.command == "serve":
        env = os.environ.copy()
        env.setdefault("REFLEX_USE_NPM", "1")
        node_bin = shutil.which("node", path=env.get("PATH"))
        if node_bin:
            env["PATH"] = f"{Path(node_bin).parent}{os.pathsep}{env.get('PATH', '')}"
        bootstrap = load_bootstrap()
        guard_legacy_database(bootstrap)
        env["MUSICMIND_BASE_DIR"] = str(bootstrap.base_dir)
        env["MUSICMIND_DB_PATH"] = bootstrap.db_path
        mode = "prod" if args.production else "dev"
        backend_port = args.port if args.production else args.port + 1
        os.chdir(config_root)
        os.execve(sys.executable,
            [sys.executable, "-m", "reflex", "run", "--env", mode,
             "--frontend-port", str(args.port), "--backend-port", str(backend_port),
             "--backend-host", args.host],
            env,
        )
    elif args.command == "db":
        from musicmind.db.schema import init_all

        bootstrap = load_bootstrap()
        guard_legacy_database(bootstrap)
        db = Database(bootstrap.db_path)
        if args.db_command == "migrate-accounts":
            from musicmind.migrations.accounts import run

            if not args.schema_only and not (args.server_id and args.owner_plex_id):
                migrate_accounts.error("--server-id and --owner-plex-id are required to assign legacy ratings")
            raise SystemExit(run(db, args.server_id, args.owner_plex_id,
                                 schema_only=args.schema_only, dry_run=args.dry_run))
        with db.connection() as conn:
            init_all(conn)
    elif args.command == "settings":
        from musicmind.config import import_legacy
        from musicmind.models.settings import SettingsError, SettingsValidationError

        try:
            bootstrap = load_bootstrap(legacy_file=args.legacy_file)
            guard_legacy_database(bootstrap)
            service = build_settings(Database(bootstrap.db_path), bootstrap)
            imported = import_legacy(service, args.legacy_file, os.environ,
                                     check=args.check, if_empty=args.if_empty)
        except SettingsValidationError as exc:
            for field, message in exc.errors.items():
                _log.error(f"{field} — {message}")
            raise SystemExit(1) from None
        except SettingsError as exc:
            _log.error(exc)
            raise SystemExit(1) from None
        if imported:
            _log.info("Legacy settings validated." if args.check else "Legacy settings imported.")
    elif args.command == "ingest":
        from musicmind.ingest import main as ingest_main

        ingest_main()
    elif args.command == "for-you":
        from datetime import datetime, timezone
        from openai import OpenAI
        from plexapi.server import PlexServer

        from musicmind.clients.integrations import PlexClient
        from musicmind.application.for_you import build as build_for_you

        try:
            bootstrap = load_bootstrap()
            guard_legacy_database(bootstrap)
            database = Database(bootstrap.db_path)
            settings = build_settings(database, bootstrap).runtime_for_existing_database()
            plex = PlexClient(lambda: settings,
                              lambda url, token: PlexServer(url, token, timeout=30)).server(settings)
            daily = build_for_you(database, settings, plex, lambda key: OpenAI(api_key=key))
            result = daily.run(datetime.now(timezone.utc), dry_run=args.dry_run)
        except Exception as exc:
            # API exception messages can contain credentials in their URLs.
            _log.error(f"For You failed ({type(exc).__name__}). Check configuration and server access.")
            raise SystemExit(1) from None
        _log.info(f"For You · {result['day']} · {result['status']}")
        for track in result.get("tracks", []):
            _log.info(f"  {track['artist']} — {track['title']}: {track['reason']}")
