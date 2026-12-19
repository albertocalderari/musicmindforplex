"""Controlled checks for admin lifecycle presentation and preview invalidation."""
import pytest
from unittest.mock import Mock

from musicmind_ui.state import build


@pytest.fixture
def state():
    ui = build(Mock(), Mock(), Mock(), auth_enabled=False)
    return ui(_reflex_internal_init=True)


@pytest.mark.parametrize(("result", "expected"), [
    ({"running": True}, "Running"),
    ({"running": False, "exit_code": 0}, "Completed"),
    ({"running": False, "exit_code": 1}, "Failed"),
    ({"running": False, "exit_code": 143, "stopped": True}, "Stopped"),
    ({"running": False, "exit_code": None}, "No recorded result / interrupted"),
])
def test_job_result_presentation(state, result, expected):
    assert state._job_result_state(result) == expected


def test_changing_album_invalidates_preview(state):
    state.resync_preview_ready = True
    state.resync_preview_requested = True
    state.set_resync_album("Another album")
    assert not state.resync_preview_ready
    assert not state.resync_preview_requested
