"""Composition entry point for background work and offline maintenance."""

import argparse
import json
import logging
import os
from pathlib import Path
import signal
import sys
import time

from musicmind.application import job_tasks, job_worker, jobs
from musicmind.clients import kubernetes
from musicmind.clients.database import Database
from musicmind.clients.database.jobs import JobStore, require_shared_schema
from musicmind.config import build as build_settings, guard_legacy_database, load_bootstrap


def build_runtime(bootstrap):
    guard_legacy_database(bootstrap)
    db = Database(bootstrap.db_path)
    return db, build_settings(db, bootstrap)


def build_service(db, settings):
    template_path = os.getenv("MUSICMIND_K8S_TEMPLATE_FILE")
    template = Path(template_path).read_text() if template_path else os.getenv("MUSICMIND_K8S_TEMPLATE")
    cluster = (kubernetes.build(json.loads(template))
               if template and os.getenv("KUBERNETES_SERVICE_HOST") else kubernetes.UnavailableJobs())
    return jobs.Jobs(JobStore(db), cluster, settings, time.time)


def _tasks(db, settings):
    from openai import OpenAI
    from plexapi.server import PlexServer

    def plex(url, token):
        if not url or not token:
            raise ValueError("Configure Plex URL and token in Settings")
        return PlexServer(url, token, timeout=30)

    def openai(key):
        if not key:
            raise ValueError("Configure an OpenAI key in Settings")
        return OpenAI(api_key=key)

    return job_tasks.Tasks(db, settings, plex, openai)


def run_local(name, args=None, *, argv=None):
    db, settings = build_runtime(load_bootstrap())
    tasks = _tasks(db, settings.runtime())
    try:
        return tasks.run(name, argv if argv is not None else args or [])
    finally:
        tasks.close()


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    worker = modes.add_parser("worker")
    worker.add_argument("execution_id")
    modes.add_parser("dispatch")
    args = parser.parse_args(argv)
    db, settings = build_runtime(load_bootstrap())
    require_shared_schema(db)
    if args.mode == "dispatch":
        build_service(db, settings).dispatch()
        return 0
    signal.signal(signal.SIGTERM, job_worker.terminate)
    try:
        return job_worker.run(JobStore(db), args.execution_id, os.environ["MUSICMIND_POD_UID"],
                              settings, lambda current: _tasks(db, current), time.time)
    except job_worker.Canceled:
        return 143


if __name__ == "__main__":
    sys.exit(main())
