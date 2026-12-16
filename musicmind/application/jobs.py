"""Shared application service for Kubernetes job control and schedules."""

import json
from uuid import UUID, uuid4

from musicmind.application.job_catalog import NAMES, conflict_keys, schedule_windows, validate
from musicmind.clients.database.jobs import ACTIVE
from musicmind.clients.kubernetes import KubernetesError, KubernetesNotConfigured


class Jobs:
    def __init__(self, store, cluster, settings, clock):
        self.store = store
        self.cluster = cluster
        self.settings = settings
        self.clock = clock

    @staticmethod
    def job_name(run_id):
        return f"musicmind-{run_id}"

    def _verify(self, run, resource):
        meta = resource["metadata"]
        labels = meta.get("labels", {})
        if (labels.get("musicmind.io/execution") != run["id"]
                or labels.get("app.kubernetes.io/instance") != self.cluster.release
                or not self.store.attach(run["id"], meta["uid"])):
            raise KubernetesError("Kubernetes Job ownership could not be verified")
        return meta

    def _launch(self, run):
        name = self.job_name(run["id"])
        try:
            resource = self.cluster.create(name, run["id"],
                                           run["name"] in {"fullsync", "group_analysis", "fingerprint",
                                                           "synapse", "synapse_full", "synapse_limited"})
        except KubernetesError as error:
            resource = None if isinstance(error, KubernetesNotConfigured) else self.cluster.get(name)
            if resource is None:
                if error.status in {400, 401, 403, 404, 422}:
                    self.store.finish(run["id"], "failed", self.clock(), 1, str(error),
                                      expected=("pending",), unsubmitted=True)
                    raise
                return
        self._verify(run, resource)

    def start(self, name, args=None, *, run_id=None, trigger="manual", schedule_slot=None):
        args = validate(name, args)
        if name == "lastfm" and trigger == "manual" and not self.settings.runtime().LASTFM_SYNC_ENABLED:
            raise ValueError("Last.fm sync is disabled in Settings.")
        run_id = UUID(run_id).hex if run_id else uuid4().hex
        run = self.store.reserve(run_id, name, args, trigger, conflict_keys(name),
                                 self.clock(), schedule_slot)
        if run["status"] == "pending" and not run["job_uid"]:
            self._launch(run)
        return self.status(name, execution_id=run_id)

    def _reconcile(self, run, *, submit_pending=False, obsolete_schedule=False):
        if not run or run["status"] not in ACTIVE:
            return run
        resource = self.cluster.get(self.job_name(run["id"]))
        if resource:
            metadata = self._verify(run, resource)
            if run["status"] == "cancelling":
                if not metadata.get("deletionTimestamp"):
                    self.cluster.delete(self.job_name(run["id"]), metadata["uid"])
            else:
                conditions = resource.get("status", {}).get("conditions", ())
                terminal = next((item for item in conditions
                                 if item["type"] in {"Complete", "Failed"} and item["status"] == "True"), None)
                if terminal:
                    status = "failed" if terminal["type"] == "Failed" else "interrupted"
                    reason = terminal.get("reason") or "Worker did not record completion"
                    self.store.finish(run["id"], status, self.clock(), 1, reason,
                                      expected=("pending", "running"))
        elif run["status"] == "cancelling":
            if run["job_uid"] or self.clock() - run["created"] > 30:
                self.store.finish(run["id"], "stopped", self.clock(), 143, expected=("cancelling",))
        elif run["job_uid"] or run["pod_uid"]:
            self.store.finish(run["id"], "interrupted", self.clock(), 1, "Kubernetes Job disappeared",
                              expected=("pending", "running"))
        elif obsolete_schedule:
            self.store.finish(run["id"], "stopped", self.clock(), 143, "Scheduled window is no longer eligible",
                              expected=("pending",), unsubmitted=True)
        elif submit_pending:
            self._launch(run)
        return self.store.get(run["id"])

    def _render(self, name, run, include_log, unavailable=False):
        result = {"name": name, "execution_id": None, "running": False, "exit_code": None,
                  "stopped": False, "log": "", "status": "unknown"}
        if name == "fullsync":
            result.update(phase="Waiting to start", progress=0, step=0)
        if run:
            state = run["status"]
            result.update(execution_id=run["id"], running=state in ACTIVE,
                          stopped=state == "stopped", exit_code=run["exit_code"],
                          status="unavailable" if unavailable else state, reason=run["reason"])
            if run["progress"]:
                result.update(json.loads(run["progress"]))
            if include_log and run["job_uid"]:
                try:
                    output = self.cluster.pod_log(run["id"], run["job_uid"], run["pod_uid"])
                    if output is None and state not in ACTIVE:
                        result["log"] = "The worker pod is no longer available."
                    elif output is not None:
                        result["log"] = output
                except KubernetesError:
                    result["log"] = "Worker logs are temporarily unavailable."
        return result

    def status(self, name, *, execution_id=None):
        if name not in NAMES:
            raise ValueError("Unknown job")
        run = self.store.get(execution_id) if execution_id else self.store.latest(name)
        if run and run["name"] != name:
            raise ValueError("Unknown job execution")
        try:
            return self._render(name, self._reconcile(run), True)
        except KubernetesError:
            return self._render(name, run, True, unavailable=True)

    def status_many(self, names):
        result = {}
        for name in names:
            run = self.store.latest(name)
            try:
                result[name] = self._render(name, self._reconcile(run), False)
            except KubernetesError:
                result[name] = self._render(name, run, False, unavailable=True)
        return result

    def stop(self, name, *, execution_id=None):
        run = self.store.get(execution_id) if execution_id else self.store.latest(name)
        if not run or run["name"] != name or run["status"] not in ACTIVE:
            raise ValueError(f"{name} is not running")
        self.store.cancel(run["id"])
        refreshed = self._reconcile(self.store.get(run["id"]))
        return self._render(name, refreshed, True)

    def dispatch(self):
        settings = self.settings.runtime()
        for active in self.store.active():
            window = schedule_windows(settings, self.clock()).get(active["name"])
            obsolete = (active["trigger"] == "scheduled" and
                        (window is None or window[0] != active["schedule_slot"]))
            try:
                self._reconcile(active, submit_pending=True, obsolete_schedule=obsolete)
            except KubernetesError:
                # Preserve the reservation for the next successful reconciliation.
                continue
        submitted = []
        now = self.clock()
        for name, window in schedule_windows(settings, now).items():
            try:
                run = self.store.reserve_scheduled(name, conflict_keys(name), now, *window,
                                                   completed_by_start=name == "for_you")
                if run:
                    self._launch(run)
                    submitted.append(self.status(name, execution_id=run["id"]))
            except (KubernetesError, ValueError):
                # Conflict, no permissions or an unavailable API are retried on a subsequent tick.
                continue
        return submitted
