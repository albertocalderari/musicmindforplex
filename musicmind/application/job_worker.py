"""Execute one claimed job and send sanitized output directly to the database."""

import contextlib
import json
import logging
import re
import signal
import sys
import threading
from queue import Empty, Full, Queue

from musicmind.application.job_catalog import GROUP_COMMANDS, STAGES, group_tasks, schedule_windows


_log = logging.getLogger(__name__)


class Canceled(BaseException):
    """The Job controller requested termination."""


class LogCapture:
    def __init__(self, store, run_id, clock, secrets):
        self.store = store
        self.run_id = run_id
        self.clock = clock
        self.secrets = tuple(sorted(filter(None, secrets), key=len, reverse=True))
        self.queue = Queue(maxsize=4096)
        self.error = None
        self.stage = None
        self.thread = threading.Thread(target=self._persist, name="job-log-writer", daemon=True)

    def _persist(self):
        while True:
            item = self.queue.get()
            done = item is None
            batch = [] if done else [item]
            while not done and len(batch) < 100:
                try:
                    item = self.queue.get_nowait()
                except Empty:
                    break
                done = item is None
                if not done:
                    batch.append(item)
            try:
                if batch:
                    self.store.append(self.run_id, batch, self.clock())
            except Exception as error:
                self.error = error
            if done:
                return

    def line(self, channel, text):
        for secret in self.secrets:
            text = text.replace(secret, "[redacted]")
        text = re.sub(r"https?://[^\s<>\x22\x27]+", "[URL redacted]", text)
        text = re.sub(r"(?i)\bauthorization\s*[:=]\s*(?:bearer|basic)\s+\S+",
                      "Authorization: [redacted]", text)
        text = re.sub(r"(?i)\b(authorization|x-plex-token|api[_-]?key)([=:]\s*)(\S+)",
                      r"\1\2[redacted]", text)
        try:
            self.queue.put_nowait((self.clock(), channel, self.stage, text))
        except Full as error:
            raise RuntimeError("Job log writer could not keep up") from error

    def set_stage(self, stage):
        sys.stdout.flush()
        sys.stderr.flush()
        self.stage = stage

    @contextlib.contextmanager
    def capture(self):
        stdout = Stream(self, "stdout")
        stderr = Stream(self, "stderr")
        handler = logging.StreamHandler(stderr)
        logger = logging.getLogger()
        previous_level, previous_handlers = logger.level, logger.handlers
        self.thread.start()
        logger.setLevel(logging.INFO)
        logger.handlers = [handler]
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                yield
        finally:
            logger.handlers = previous_handlers
            logger.setLevel(previous_level)
            try:
                stdout.flush()
                stderr.flush()
            finally:
                self.queue.put(None)
                self.thread.join()
            if self.error:
                raise RuntimeError("Job logs could not be stored") from self.error


class Stream:
    encoding = "utf-8"

    def __init__(self, writer, channel):
        self.writer = writer
        self.channel = channel
        self.remainder = ""
        self.lock = threading.Lock()

    def write(self, text):
        with self.lock:
            lines = (self.remainder + text).split("\n")
            self.remainder = lines.pop()
            for line in lines:
                self.writer.line(self.channel, line + "\n")
        return len(text)

    def flush(self):
        with self.lock:
            if self.remainder:
                self.writer.line(self.channel, self.remainder)
                self.remainder = ""

    def isatty(self):
        return False


def _step(tasks, name, args, *, scheduled=False, started=None):
    try:
        return tasks.run(name, args, scheduled=scheduled, started=started)
    except (Exception, SystemExit) as error:
        _log.error(f"{name} failed ({type(error).__name__}).")
        return 1


def _group(tasks, name, capture):
    errors = []
    for task in group_tasks(name, tasks.settings):
        capture.set_stage(task)
        _log.info(f"Starting {task}")
        code = _step(tasks, task, [])
        _log.info(f"{task} finished (exit {code})")
        if code:
            errors.append(task)
    if errors:
        _log.info(f"Section finished with failures: {', '.join(errors)}")
    return int(bool(errors))


def _full_sync(tasks, store, run_id, capture):
    outcomes = {}
    total = len(STAGES)
    for stage, (label, task, prerequisites) in STAGES.items():
        capture.set_stage(stage)
        step = sum(state == "succeeded" for state in outcomes.values())
        store.progress(run_id, {"phase": label, "progress": round(step / total * 94),
                                "step": step, "stages": outcomes})
        failed = [parent for parent in prerequisites if outcomes[parent] != "succeeded"]
        if failed:
            _log.info(f"Skipping {label}. Failed prerequisites: {', '.join(failed)}.")
            outcomes[stage] = "skipped"
            continue
        _log.info(label)
        outcomes[stage] = "failed" if _step(tasks, task, []) else "succeeded"
    step = sum(state == "succeeded" for state in outcomes.values())
    successful = step == total
    phase = "Full sync complete" if successful else "Stopped with an error"
    store.progress(run_id, {"phase": phase, "progress": 100 if successful else round(step / total * 94),
                            "step": step, "stages": outcomes})
    _log.info(phase)
    return int(not successful)


def run(store, run_id, pod_uid, settings_service, task_builder, clock):
    started = clock()
    if not store.claim(run_id, pod_uid, started):
        return 0
    record = store.get(run_id)
    name, args = record["name"], json.loads(record["args"])
    try:
        settings = settings_service.runtime()
        scheduled = record["trigger"] == "scheduled"
        if scheduled:
            window = schedule_windows(settings, started).get(name)
            if window is None or window[0] != record["schedule_slot"]:
                store.finish(run_id, "stopped", clock(), 143, "Scheduled window is no longer eligible",
                             expected=("running",))
                return 143
        capture = LogCapture(store, run_id, clock, (
            settings.PLEX_TOKEN, settings.OPENAI_KEY, settings.LASTFM_KEY, settings.ACOUSTID_KEY,
        ))
        tasks = task_builder(settings)
        with capture.capture():
            try:
                if name == "fullsync":
                    code = _full_sync(tasks, store, run_id, capture)
                elif name in GROUP_COMMANDS:
                    code = _group(tasks, name, capture)
                else:
                    code = _step(tasks, name, args, scheduled=scheduled, started=started)
            finally:
                tasks.close()
        store.finish(run_id, "failed" if code else "succeeded", clock(), code, expected=("running",))
        return code
    except Canceled:
        store.finish(run_id, "interrupted", clock(), 143, "Worker terminated", expected=("running",))
        return 143
    except Exception as error:
        reason = f"Job setup or logging failed ({type(error).__name__})."
        _log.error(reason)
        store.finish(run_id, "failed", clock(), 1, reason, expected=("running",))
        return 1


def terminate(_signal, _frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise Canceled
