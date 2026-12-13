"""Namespaced Job operations via the in-cluster Kubernetes API."""

import os
from pathlib import Path

import requests


_TOKEN_PATH = Path("/var/run/secrets/kubernetes.io/serviceaccount")


class KubernetesError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class KubernetesNotConfigured(KubernetesError):
    """The installation has no Kubernetes submission client."""


class KubernetesJobs:
    def __init__(self, namespace, template, release, token_path, host):
        self.namespace = namespace
        self.template = template
        self.release = release
        self.token_path = token_path
        self.url = f"{host}/apis/batch/v1/namespaces/{namespace}/jobs"
        self.pods_url = f"{host}/api/v1/namespaces/{namespace}/pods"

    def _request(self, method, name="", body=None, *, url=None, params=None, plain_text=False):
        try:
            token = (self.token_path / "token").read_text().strip()
            response = requests.request(
                method, url or (f"{self.url}/{name}" if name else self.url), json=body, params=params,
                headers={"Authorization": f"Bearer {token}"}, timeout=10,
                verify=str(self.token_path / "ca.crt"),
            )
            if not response.ok:
                raise KubernetesError(f"Kubernetes request failed ({response.status_code})", response.status_code)
            return response.content.decode("utf-8", errors="replace") if plain_text else response.json()
        except (OSError, requests.RequestException, ValueError) as error:
            raise KubernetesError("Kubernetes Job service unavailable") from error

    def get(self, name):
        try:
            return self._request("GET", name)
        except KubernetesError as error:
            if error.status == 404:
                return None
            raise

    def pod_log(self, run_id, job_uid, pod_uid):
        pods = self._request("GET", url=self.pods_url, params={
            "labelSelector": f"app.kubernetes.io/instance={self.release},musicmind.io/execution={run_id}",
        })
        for pod in pods["items"]:
            meta = pod["metadata"]
            if pod_uid and meta["uid"] != pod_uid:
                continue
            if not any(owner.get("controller") and owner["kind"] == "Job" and owner["uid"] == job_uid
                       for owner in meta.get("ownerReferences", ())):
                continue
            try:
                return self._request("GET", url=f"{self.pods_url}/{meta['name']}/log",
                                     params={"container": "worker", "tailLines": 500,
                                             "limitBytes": 131072}, plain_text=True)
            except KubernetesError as error:
                if error.status == 404:
                    return None
                if error.status == 400 and pod.get("status", {}).get("phase") == "Pending":
                    return ""
                raise
        return None

    def create(self, name, run_id, long_running):
        pod_spec = dict(self.template)
        container = dict(pod_spec.pop("worker"))
        container.update(
            name="worker", command=["/app/docker-entrypoint.sh"],
            args=["python3", "-m", "musicmind.job_runtime", "worker", run_id],
        )
        if long_running and "longResources" in pod_spec:
            container["resources"] = pod_spec["longResources"]
        deadline = pod_spec.pop("longDeadlineSeconds", 604800)
        short_deadline = pod_spec.pop("deadlineSeconds", 14400)
        pod_spec.pop("longResources", None)
        labels = {"app.kubernetes.io/instance": self.release, "musicmind.io/execution": run_id}
        return self._request("POST", body={
            "apiVersion": "batch/v1", "kind": "Job",
            "metadata": {"name": name, "labels": labels},
            "spec": {
                "parallelism": 1, "completions": 1, "backoffLimit": 0,
                "ttlSecondsAfterFinished": 86400,
                "activeDeadlineSeconds": deadline if long_running else short_deadline,
                "template": {
                    "metadata": {"labels": labels},
                    "spec": {
                        **pod_spec, "containers": [container], "restartPolicy": "Never",
                        "automountServiceAccountToken": False,
                    },
                },
            },
        })

    def delete(self, name, job_uid):
        try:
            self._request("DELETE", name, {
                "apiVersion": "v1", "kind": "DeleteOptions",
                "preconditions": {"uid": job_uid}, "propagationPolicy": "Foreground",
            })
        except KubernetesError as error:
            if error.status != 404:
                raise


class UnavailableJobs:
    release = None

    def pod_log(self, run_id, job_uid, pod_uid):
        raise KubernetesError("Kubernetes jobs are unavailable in this installation")

    def get(self, name):
        raise KubernetesError("Kubernetes jobs are unavailable in this installation")

    def create(self, name, run_id, long_running):
        raise KubernetesNotConfigured("Kubernetes jobs are unavailable in this installation", 403)

    def delete(self, name, job_uid):
        raise KubernetesError("Kubernetes jobs are unavailable in this installation")


def build(template):
    namespace = (_TOKEN_PATH / "namespace").read_text().strip()
    return KubernetesJobs(namespace, template, os.environ.get("MUSICMIND_K8S_RELEASE", "musicmind"), _TOKEN_PATH,
                          "https://kubernetes.default.svc")
