"""Durable execution, conflict admission, pod output and group behavior."""

import sys
import asyncio
import logging
import threading
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from plexapi.exceptions import NotFound as PlexNotFound

from musicmind.application import job_worker
from musicmind.application.job_tasks import Tasks
from musicmind.application.jobs import Jobs
from musicmind.clients.database import Database
from musicmind.clients.database.jobs import JobStore, init_schema
from musicmind.clients.kubernetes import KubernetesError
from musicmind.db.schema import init_all
from musicmind_ui import jobs
from musicmind_ui.job_definitions import JOB_GROUPS


class Cluster:
    release = "test"

    def __init__(self):
        self.jobs = {}
        self.launches = []
        self.pod_logs = {}
        self.delay_response = False
        self.offline = False

    def get(self, name):
        if self.offline:
            raise KubernetesError("Unavailable")
        return self.jobs.get(name)

    def pod_log(self, run_id, job_uid, pod_uid):
        return self.pod_logs.get((run_id, job_uid, pod_uid), "")

    def create(self, name, run_id, long_running):
        self.launches.append((name, run_id, long_running))
        if name in self.jobs:
            raise KubernetesError("Exists", 409)
        self.jobs[name] = {"metadata": {"name": name, "uid": name + "-uid", "labels": {
            "app.kubernetes.io/instance": self.release, "musicmind.io/execution": run_id,
        }}}
        if self.delay_response:
            raise KubernetesError("Timeout")
        return self.jobs[name]

    def delete(self, name, job_uid):
        resource = self.jobs[name]
        assert resource["metadata"]["uid"] == job_uid
        resource["metadata"]["deletionTimestamp"] = "now"


@pytest.fixture
def system(tmp_path):
    db = Database(tmp_path / "jobs.sqlite")
    with db.connection() as conn:
        init_schema(conn)
    store = JobStore(db)
    settings = SimpleNamespace(
        LASTFM_KEY="private-lastfm-key", LASTFM_USER="user", LASTFM_SYNC_ENABLED=True, LASTFM_HOURLY_ENABLED=True,
        FOR_YOU_TIMEZONE="Europe/London", FOR_YOU_TIME="00:00", FOR_YOU_ENABLED=False,
        OPENAI_KEY="private-openai-key", PLEX_URL="", PLEX_TOKEN="", ACOUSTID_KEY="",
    )
    provider = SimpleNamespace(runtime=lambda: settings)
    cluster = Cluster()
    clock = Mock(return_value=1_209_600)
    return Jobs(store, cluster, provider, clock), store, cluster, provider, clock


def test_section_buttons_cover_every_listed_job():
    for label, _, entries in JOB_GROUPS:
        assert jobs.GROUP_COMMANDS[f"group_{label.lower()}"] == tuple(name for name, _, _ in entries)


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize(("missing", "message"), [
    ("artist", "No artist matched in Plex."),
    ("album", "No album matched for that artist in Plex."),
    ("tracks", "The matched Plex album has no tracks to refresh."),
])
def test_album_refresh_records_no_match_as_failed(system, apply, missing, message, capsys):
    service, store, _, provider, clock = system
    provider.runtime().MUSIC_LIB = "Music"
    plex = Mock()
    search = plex.library.section.return_value.search
    artist = Mock()
    search.return_value = [] if missing == "artist" else [artist]
    if missing == "album":
        artist.album.side_effect = PlexNotFound("private Plex response")
    else:
        artist.album.return_value.tracks.return_value = []
    tasks = Tasks(store.db, provider.runtime(), Mock(return_value=plex), Mock())
    args = ["Artist", "Album"] + (["--run"] if apply else [])
    run_id = service.start("resync", args)["execution_id"]

    assert job_worker.run(store, run_id, "pod", provider, lambda _: tasks, clock) == 1

    result = service.status("resync", execution_id=run_id)
    assert result["status"] == "failed"
    output = capsys.readouterr().err
    assert message in output
    assert "private Plex response" not in output


def test_album_refresh_previews_and_applies_a_match(system):
    service, store, _, provider, clock = system
    provider.runtime().MUSIC_LIB = "Music"
    plex = Mock()
    album = Mock(title="Album", year=2026)
    album.tracks.return_value = [SimpleNamespace(
        ratingKey=23, title="Track", duration=1000, viewCount=0, lastViewedAt=None,
        userRating=None, addedAt=None, updatedAt=None,
    )]
    artist = Mock(title="Artist", genres=[])
    artist.album.return_value = album
    plex.library.section.return_value.search.return_value = [artist]
    tasks = Tasks(store.db, provider.runtime(), Mock(return_value=plex), Mock())
    with store.db.connection() as conn:
        init_all(conn)

    preview = service.start("resync", ["Artist", "Album"])["execution_id"]
    assert job_worker.run(store, preview, "preview-pod", provider, lambda _: tasks, clock) == 0
    assert service.status("resync", execution_id=preview)["status"] == "succeeded"
    with store.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tracks").scalar() == 0

    apply = service.start("resync", ["Artist", "Album", "--run"])["execution_id"]
    assert job_worker.run(store, apply, "apply-pod", provider, lambda _: tasks, clock) == 0
    assert service.status("resync", execution_id=apply)["status"] == "succeeded"
    with store.db.connection() as conn:
        assert tuple(conn.execute("SELECT artist, album, title FROM tracks").one()) == ("Artist", "Album", "Track")


def test_group_continues_after_failure_without_creating_child_jobs(system, capsys):
    service, store, cluster, provider, clock = system
    execution_id = service.start("group_analysis")["execution_id"]
    tasks = Mock(settings=provider.runtime())
    tasks.run.side_effect = [0, 1, 0]

    assert job_worker.run(store, execution_id, "pod", provider, lambda _: tasks, clock) == 1
    assert [call.args[0] for call in tasks.run.call_args_list] == ["gaps", "fingerprint", "copyforward"]
    assert len(cluster.launches) == 1
    result = service.status("group_analysis")
    assert result["exit_code"] == 1
    assert "Section finished with failures: fingerprint" in capsys.readouterr().err


def test_full_sync_skips_dependents_but_runs_independent_tasks_in_one_job(system):
    service, store, cluster, provider, clock = system
    execution = service.start("fullsync")["execution_id"]
    tasks = Mock(settings=provider.runtime())
    tasks.run.side_effect = lambda name, *args, **kwargs: int(name == "fingerprint")

    assert job_worker.run(store, execution, "pod", provider, lambda _: tasks, clock) == 1
    result = service.status("fullsync")
    assert result["stages"]["fingerprint"] == "failed"
    for name in ("copy_forward", "recording_mbids", "synapse"):
        assert result["stages"][name] == "skipped"
    assert result["stages"]["ai_enrich"] == "succeeded"
    assert result["progress"] < 100
    assert len(cluster.launches) == 1
    assert [call.args[0] for call in tasks.run.call_args_list][:2] == ["plex_scan", "ingest"]


@pytest.mark.parametrize(("first", "second"), [
    ("gaps", "group_analysis"), ("group_analysis", "gaps"),
    ("synapse_count", "synapse_full"), ("group_library", "fullsync"),
    ("fullsync", "fingerprint"), ("for_you", "plex_history"),
])
def test_overlapping_jobs_are_rejected(system, first, second):
    service, _, cluster, _, _ = system
    service.start(first)
    with pytest.raises(ValueError, match=f"{first} is running"):
        service.start(second)
    assert len(cluster.launches) == 1


def test_two_concurrent_submissions_only_launch_once(system):
    service, _, cluster, _, _ = system
    gate = threading.Barrier(2)
    results = []

    def start():
        gate.wait()
        try:
            results.append(service.start("fingerprint")["execution_id"])
        except ValueError:
            results.append("rejected")

    workers = [threading.Thread(target=start) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    assert results.count("rejected") == 1
    assert len(cluster.launches) == 1


def test_ambiguous_creation_gets_adopted_and_worker_claim_stays_unique(system):
    service, store, cluster, provider, clock = system
    cluster.delay_response = True
    key = "12345678876543211234567887654321"
    result = service.start("ingest", run_id=key)
    assert result["status"] == "pending"
    assert service.start("ingest", run_id=key)["execution_id"] == key
    tasks = Mock()
    tasks.run.return_value = 0
    assert job_worker.run(store, key, "pod1", provider, lambda _: tasks, clock) == 0
    assert job_worker.run(store, key, "pod2", provider, lambda _: tasks, clock) == 0
    assert tasks.run.call_count == 1
    assert len(cluster.launches) == 1


def test_failed_ownership_lookup_does_not_release_a_pending_reservation(system):
    service, store, cluster, _, _ = system
    run_id = "12" * 16
    create = cluster.create

    def ambiguous_create(*args):
        create(*args)
        cluster.offline = True
        raise KubernetesError("Timeout")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cluster, "create", ambiguous_create)
        with pytest.raises(KubernetesError, match="Unavailable"):
            service.start("ingest", run_id=run_id)
    with pytest.raises(ValueError, match="ingest is running"):
        service.start("ingest")
    assert store.get(run_id)["status"] == "pending"
    cluster.offline = False
    assert service.status("ingest")["execution_id"] == run_id
    assert store.get(run_id)["job_uid"] == service.job_name(run_id) + "-uid"
    assert len(cluster.launches) == 1


def test_dispatch_recovers_reservation_and_checks_ownership_before_adoption(system):
    service, store, cluster, provider, clock = system
    provider.runtime().LASTFM_HOURLY_ENABLED = False
    run_id = "aa" * 16
    store.reserve(run_id, "ingest", [], "manual", {"ingest"}, clock())
    service.dispatch()
    assert store.get(run_id)["job_uid"] == service.job_name(run_id) + "-uid"
    assert len(cluster.launches) == 1
    cluster.jobs[service.job_name(run_id)]["metadata"]["labels"]["app.kubernetes.io/instance"] = "other"
    assert service.status("ingest")["status"] == "unavailable"
    with pytest.raises(KubernetesError, match="ownership"):
        service.stop("ingest")
    assert "deletionTimestamp" not in cluster.jobs[service.job_name(run_id)]["metadata"]


def test_cancellation_holds_admission_until_foreground_deletion(system):
    service, _, cluster, _, _ = system
    execution_id = service.start("synapse")["execution_id"]
    assert service.stop("synapse", execution_id=execution_id)["status"] == "cancelling"
    with pytest.raises(ValueError):
        service.start("synapse_full")
    cluster.jobs.clear()
    assert service.status("synapse")["status"] == "stopped"
    assert service.start("synapse")["execution_id"] != execution_id


def test_missing_job_is_interrupted_but_outage_and_completed_ttl_preserve_status(system):
    service, store, cluster, _, clock = system
    execution_id = service.start("ingest")["execution_id"]
    cluster.offline = True
    assert service.status("ingest")["status"] == "unavailable"
    cluster.offline = False
    cluster.jobs.clear()
    assert service.status("ingest")["status"] == "interrupted"
    fresh = service.start("ingest")["execution_id"]
    store.finish(fresh, "succeeded", clock(), 0)
    cluster.jobs.clear()
    assert service.status("ingest")["status"] == "succeeded"


def test_output_pins_execution_and_redacts_credentials(system, capsys):
    service, store, cluster, provider, clock = system
    first = service.start("ingest")["execution_id"]
    def emit(*args, **kwargs):
        logger = logging.getLogger(__name__)
        logger.info("one")
        logger.error("failing %s %s", "private-openai-key", "https://example.test?X-Plex-Token=secret")
        return 1

    tasks = Mock()
    tasks.run.side_effect = emit
    assert job_worker.run(store, first, "pod", provider, lambda _: tasks, clock) == 1
    output = capsys.readouterr().err
    assert "Worker started ingest\n" in output
    assert "one\n" in output
    assert "Worker finished ingest (exit 1)\n" in output
    assert "private-openai-key" not in output
    assert "secret" not in output
    first_run = store.get(first)
    cluster.pod_logs[(first, first_run["job_uid"], "pod")] = output
    second = service.start("ingest")["execution_id"]
    assert service.status("ingest", execution_id=first)["log"] == output
    assert service.status("ingest", execution_id=second)["log"] == ""
    cluster.pod_logs[(first, first_run["job_uid"], "pod")] = None
    assert service.status("ingest", execution_id=first)["log"] == "The worker pod is no longer available."


def test_dispatch_reads_changed_settings_and_retries_the_current_slot(system):
    service, store, cluster, provider, clock = system
    settings = provider.runtime()
    settings.LASTFM_HOURLY_ENABLED = False
    assert service.dispatch() == []
    settings.LASTFM_HOURLY_ENABLED = True
    settings.LASTFM_SYNC_ENABLED = False
    assert service.dispatch() == []
    with pytest.raises(ValueError, match="Last.fm sync is disabled"):
        service.start("lastfm")
    settings.LASTFM_SYNC_ENABLED = True
    run, = service.dispatch()
    assert run["name"] == "lastfm"
    assert service.dispatch() == []
    store.finish(run["execution_id"], "failed", clock(), 1)
    clock.return_value += 299
    assert service.dispatch() == []
    clock.return_value += 1
    retry, = service.dispatch()
    assert retry["execution_id"] != run["execution_id"]
    assert len(cluster.launches) == 2


def test_dispatch_gives_daily_work_priority_over_hourly_plex_history(system):
    service, store, _, provider, clock = system
    settings = provider.runtime()
    settings.FOR_YOU_ENABLED = True
    settings.PLEX_URL = "http://plex.invalid"
    settings.PLEX_TOKEN = "private-plex-token"
    settings.LASTFM_HOURLY_ENABLED = False
    run, = service.dispatch()
    assert run["name"] == "for_you"
    assert service.dispatch() == []
    store.finish(run["execution_id"], "succeeded", clock(), 0)
    hourly, = service.dispatch()
    assert hourly["name"] == "plex_history"


def test_dispatch_waits_for_configured_local_generation_time(system):
    service, store, _, provider, clock = system
    settings = provider.runtime()
    settings.FOR_YOU_ENABLED = True
    settings.FOR_YOU_TIME = "06:30"
    settings.PLEX_URL, settings.PLEX_TOKEN = "http://plex.invalid", "secret"
    settings.LASTFM_HOURLY_ENABLED = False
    # London is on summer time, so 06:30 local is 05:30 UTC.
    clock.return_value = datetime(2026, 7, 1, 5, 29, tzinfo=timezone.utc).timestamp()
    hourly, = service.dispatch()
    assert hourly["name"] == "plex_history"
    store.finish(hourly["execution_id"], "succeeded", clock(), 0)
    assert service.dispatch() == []

    clock.return_value += 60
    daily, = service.dispatch()
    assert daily["name"] == "for_you"
    assert store.get(daily["execution_id"])["schedule_slot"] == "2026-07-01"
    store.finish(daily["execution_id"], "succeeded", clock(), 0)
    assert service.dispatch() == []


@pytest.mark.parametrize("scheduled", [False, True])
def test_daily_completion_after_midnight_does_not_satisfy_the_new_day(system, scheduled):
    service, store, _, provider, clock = system
    settings = provider.runtime()
    settings.FOR_YOU_ENABLED = True
    settings.PLEX_URL, settings.PLEX_TOKEN = "http://plex.invalid", "secret"
    settings.LASTFM_HOURLY_ENABLED = False
    started = datetime(2026, 3, 28, 23, 59, tzinfo=timezone.utc).timestamp()
    clock.return_value = started
    first = service.dispatch()[0] if scheduled else service.start("for_you")
    tasks = Mock()

    def cross_midnight(*args, **kwargs):
        clock.return_value += 120
        return 0

    tasks.run.side_effect = cross_midnight
    assert job_worker.run(store, first["execution_id"], "pod", provider, lambda _: tasks, clock) == 0
    tasks.run.assert_called_once_with("for_you", [], scheduled=scheduled, started=started)
    second, = service.dispatch()
    assert store.get(second["execution_id"])["schedule_slot"] == "2026-03-29"


def test_worker_rejects_a_scheduled_job_that_boots_in_another_hour(system):
    service, store, _, provider, clock = system
    first, = service.dispatch()
    clock.return_value += 3600
    builder = Mock()

    assert job_worker.run(store, first["execution_id"], "late-pod", provider, builder, clock) == 143
    builder.assert_not_called()
    assert service.status("lastfm")["status"] == "stopped"
    second, = service.dispatch()
    assert second["execution_id"] != first["execution_id"]


def test_earlier_daily_success_is_preserved_when_returning_to_a_timezone(system):
    service, store, _, provider, clock = system
    settings = provider.runtime()
    settings.FOR_YOU_ENABLED = True
    settings.PLEX_URL, settings.PLEX_TOKEN = "http://plex.invalid", "secret"
    settings.LASTFM_HOURLY_ENABLED = False
    clock.return_value = datetime(2026, 10, 25, 12, tzinfo=timezone.utc).timestamp()
    first, = service.dispatch()
    store.finish(first["execution_id"], "succeeded", clock(), 0)
    settings.FOR_YOU_TIMEZONE = "Pacific/Kiritimati"
    second, = service.dispatch()
    store.finish(second["execution_id"], "succeeded", clock(), 0)
    assert store.get(first["execution_id"])["schedule_slot"] == "2026-10-25"
    assert store.get(second["execution_id"])["schedule_slot"] == "2026-10-26"
    settings.FOR_YOU_TIMEZONE = "Europe/London"
    assert all(result["name"] != "for_you" for result in service.dispatch())


def test_manual_hourly_success_survives_a_later_manual_failure(system):
    service, store, _, _, clock = system
    first = service.start("lastfm")
    store.finish(first["execution_id"], "succeeded", clock(), 0)
    second = service.start("lastfm")
    store.finish(second["execution_id"], "failed", clock(), 1)
    assert service.dispatch() == []


def test_plex_history_retries_at_its_next_hour(system):
    service, store, _, provider, clock = system
    settings = provider.runtime()
    settings.PLEX_URL, settings.PLEX_TOKEN = "http://plex.invalid", "secret"
    settings.LASTFM_HOURLY_ENABLED = False
    first, = service.dispatch()
    store.finish(first["execution_id"], "failed", clock(), 1)
    clock.return_value += 3599
    assert service.dispatch() == []
    clock.return_value += 1
    retry, = service.dispatch()
    assert retry["execution_id"] != first["execution_id"]


def test_daily_failure_retries_after_five_minutes_in_the_same_slot(system):
    service, store, _, provider, clock = system
    settings = provider.runtime()
    settings.FOR_YOU_ENABLED = True
    settings.PLEX_URL, settings.PLEX_TOKEN = "http://plex.invalid", "secret"
    settings.LASTFM_HOURLY_ENABLED = False
    daily, = service.dispatch()
    store.finish(daily["execution_id"], "failed", clock(), 1)
    clock.return_value += 299
    hourly, = service.dispatch()
    assert hourly["name"] == "plex_history"
    store.finish(hourly["execution_id"], "succeeded", clock(), 0)
    clock.return_value += 1
    retry, = service.dispatch()
    assert retry["execution_id"] != daily["execution_id"]
    assert store.get(retry["execution_id"])["schedule_slot"] == store.get(daily["execution_id"])["schedule_slot"]


def test_simultaneous_dispatchers_admit_one_execution_for_the_slot(system):
    service, _, cluster, _, _ = system
    gate = threading.Barrier(2)
    results = []

    def dispatch():
        gate.wait(timeout=5)
        results.extend(service.dispatch())

    workers = [threading.Thread(target=dispatch) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    assert len(results) == len(cluster.jobs) == 1
    assert {run_id for _, run_id, _ in cluster.launches} == {results[0]["execution_id"]}


def test_worker_flushes_partial_output_before_recording_interruption(system, capsys):
    service, store, _, provider, clock = system
    execution_id = service.start("ingest")["execution_id"]

    def emit(*args, **kwargs):
        sys.stdout.write("interrupted partial line")
        raise job_worker.Canceled

    tasks = Mock()
    tasks.run.side_effect = emit
    assert job_worker.run(store, execution_id, "pod", provider, lambda _: tasks, clock) == 143
    result = service.status("ingest", execution_id=execution_id)
    assert result["status"] == "interrupted"
    assert capsys.readouterr().out == "interrupted partial line"


def test_start_stays_inline_and_select_job_resolves_labels():
    asyncio.run(_start_stays_inline_and_select_job_resolves_labels())


async def _start_stays_inline_and_select_job_resolves_labels():
    from musicmind_ui.state import build

    ui = build(Mock(), Mock(), Mock(), auth_enabled=False)

    class State:
        poll_jobs = ui.poll_jobs
        job_service = Mock()
        job_service.start.return_value = {"execution_id": "run"}
        job_load = AsyncMock()
        jobs_load = AsyncMock()
        pending_jobs = []
        job_errors = {}
        job_dialog_open = False

        async def watch_job(self):
            if False:
                yield

    for name, label in [("ingest", "Sync Plex Library"), ("lastfm", "Sync Last.fm")]:
        state = State()
        State.job_service.reset_mock()
        async for _ in ui.start_job.fn(state, name):
            pass
        State.job_service.start.assert_called_once_with(name)
        assert not state.job_dialog_open
        assert state.pending_jobs == []
        assert not state.job_errors[name]
        async for _ in ui.select_job.fn(state, name):
            pass
        assert state.selected_job_label == label
        assert state.job_dialog_open
