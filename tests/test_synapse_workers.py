"""Dependency probing and worker cleanup must not fail once per library track."""
import os
import time
from unittest.mock import Mock, patch

import pytest

from musicmind.analysis import synapse_analyze as analysis


@pytest.mark.parametrize('returncode,available', [(0, True), (1, False)])
def test_vi_probes_actual_algorithm(returncode, available):
    with patch.object(analysis.os.path, 'exists', return_value=True), patch('subprocess.run', return_value=Mock(returncode=returncode)) as run:
        assert analysis.vi_model_available() is available
        assert 'TensorflowPredictMusiCNN' in run.call_args.args[0][-1]


def _test_worker(connection):
    with connection:
        while True:
            try:
                filepath, _, _ = connection.recv()
            except EOFError:
                return
            if filepath == "crash":
                os._exit(42)
            if filepath == "hang":
                time.sleep(30)
            connection.send({"synapse": ("ok", os.getpid()), "vi": None})


@pytest.mark.parametrize(("bad_track", "error"), [
    ("crash", "exited"),
    ("hang", "exceeded"),
])
def test_reuses_worker_and_recovers_from_failure(monkeypatch, bad_track, error):
    monkeypatch.setattr(analysis, "_analysis_worker", _test_worker)
    with analysis.AnalysisWorker() as worker:
        first = worker.analyze("first", timeout=10)
        assert first["synapse"][0] == "ok"
        assert worker.analyze("second") == first
        failed = worker.analyze(bad_track, timeout=0.25)
        assert failed["synapse"][0] == "error"
        assert error in failed["synapse"][1]
        assert failed["vi"] is None
        recovered = worker.analyze("third", timeout=10)
        assert recovered["synapse"][0] == "ok"
        assert recovered != first
        process = worker._process
    assert process._closed
