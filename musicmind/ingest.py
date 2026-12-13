"""Legacy command entry point for the ingest workflow."""

import logging


def main():
    from musicmind.job_runtime import run_local

    return run_local("ingest")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
