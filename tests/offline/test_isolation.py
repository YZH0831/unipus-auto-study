"""Boundary self-tests. Audit probes never need working external endpoints."""
import os
import socket
import sys
import tempfile
from pathlib import Path

import pytest

from upc import browser, secret


@pytest.mark.parametrize("event", [
    "socket.getaddrinfo", "socket.connect", "subprocess.Popen", "os.system",
    "os.startfile", "urllib.Request", "webbrowser.open",
])
def test_audit_dispatch(offline_guard, event):
    assert not offline_guard.events
    with pytest.raises(PermissionError, match="Blocked offline"):
        sys.audit(event, "synthetic")
    assert offline_guard.events.pop() == event


def test_live_socket_constructor_is_blocked(offline_guard):
    with pytest.raises(PermissionError):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM):
            pytest.fail("network socket creation was not blocked")
    assert offline_guard.events.pop() == "socket.__new__"


@pytest.mark.parametrize("label", ["Playwright", "DPAPI"])
def test_platform_calls_are_substituted(offline_guard, label):
    with pytest.raises(PermissionError):
        if label == "Playwright":
            browser.sync_playwright()
        else:
            secret._protect(b"test")
    assert offline_guard.events.pop() == label


@pytest.mark.parametrize("path", ["config.yaml", "config.yaml.webbak", "state/private",
                                   "data/answers.json", "logs/a", "output/b", "mobile/shots/x"])
def test_guard_blocks_private_reads(offline_guard, path):
    # Simulate the audit event without opening any real file.
    with pytest.raises(PermissionError):
        sys.audit("open", str(offline_guard.root / path), "r", os.O_RDONLY)
    assert offline_guard.events.pop() == "private data"


def test_write_isolation(offline_guard, sandbox):
    with pytest.raises(PermissionError):
        sys.audit("open", str(offline_guard.root / "canary"), "w", os.O_CREAT)
    assert offline_guard.events.pop() == "repository write"
    assert Path.cwd() == sandbox
    assert Path(tempfile.gettempdir()) == sandbox
    assert Path.home().is_relative_to(sandbox)
    local = sandbox / "config.yaml"
    local.write_bytes(b"temporary")
    assert local.read_bytes() == b"temporary"


def test_outside_workspace_is_denied(offline_guard, sandbox):
    with pytest.raises(PermissionError):
        sys.audit("open", str(sandbox.parent / "sibling-private"), "r", os.O_RDONLY)
    assert offline_guard.events.pop() == "outside sandbox"
