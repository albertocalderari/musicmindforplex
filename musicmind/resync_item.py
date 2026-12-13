"""Legacy command entry point for the resync item workflow."""

import logging
import argparse


def main():
    parser = argparse.ArgumentParser(
        description="Resync one artist/album's metadata from Plex"
    )
    parser.add_argument("--artist", required=True)
    parser.add_argument("--album", required=True)
    parser.add_argument(
        "--run",
        action="store_true",
        help="Actually write to the DB (default is dry run)",
    )
    args = parser.parse_args()

    from musicmind.job_runtime import run_local

    return run_local("resync", [args.artist, args.album] + (["--run"] if args.run else []))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    raise SystemExit(main())
