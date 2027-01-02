import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No test touches the network: name lookups and connections fail."""
    def refuse(*args, **kwargs):
        raise OSError("tests are offline")

    for name in ("getaddrinfo", "create_connection"):
        monkeypatch.setattr(socket, name, refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture(autouse=True)
def tracked_from_december(monkeypatch):
    """The test cases are dated around December 2026 and expect tracking to begin on its first day, whatever the
    configured start date is."""
    from pipeline.common import config

    monkeypatch.setitem(config(), "tracking_start", "2026-12-01")
    monkeypatch.delitem(config(), "complete_from", raising=False)
