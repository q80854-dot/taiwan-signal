"""G1 測試共用：封鎖網路、產生合成快照、預設開啟 AGENT_ENABLED。"""
import socket

import pytest

from agent_helpers import NOW, snap_bytes



@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def _blocked(*a, **k):
        raise AssertionError("agents 測試不得連網")
    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)


@pytest.fixture(autouse=True)
def _agent_env(monkeypatch):
    monkeypatch.setenv("AGENT_ENABLED", "1")
    monkeypatch.delenv("AGENT_APPROVED_PROVIDERS", raising=False)
    monkeypatch.delenv("AGENT_APPROVED_DATA_CLASSES", raising=False)


@pytest.fixture
def snapshot():
    from agents.snapshot import parse_snapshot
    return parse_snapshot(snap_bytes(), now=NOW)
