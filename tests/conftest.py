import pytest

from lvmcp import runner, server


@pytest.fixture(autouse=True)
def no_labview_memory(monkeypatch):
    """Unit tests never ask LabVIEW which VIs it holds; tests of the guard patch these again."""
    monkeypatch.setattr(server, "_get_prop", lambda target, prop, cls="auto": f'{prop} = "{target}" (Path)')
    monkeypatch.setattr(runner, "remember", lambda p: None)
    monkeypatch.setattr(runner, "owner", lambda name: None)
    monkeypatch.setattr(server, "_verified", set())
    monkeypatch.setattr(runner, "state", lambda path: "idle")
    monkeypatch.setattr(runner, "running", lambda: True)
