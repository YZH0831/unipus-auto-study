"""Offline pytest defaults. Loaded before test modules and application imports."""
import os
import random
import socket
import sys
import tempfile
from pathlib import Path

import pytest

from offline.guard import OfflineGuard

pytest_plugins = ["offline.flow"]
ROOT = Path(__file__).resolve().parent
guard = OfflineGuard(ROOT)
collect_ignore = ["tests/smoke_browser.py", "tools/test_verify.py"]


def pytest_configure(config):
    # urllib3 otherwise probes IPv6 by creating a loopback socket at import.
    config._original_ipv6 = socket.has_ipv6
    socket.has_ipv6 = False
    config._old_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    guard.enable()


def pytest_unconfigure(config):
    guard.active = False
    socket.has_ipv6 = config._original_ipv6
    sys.dont_write_bytecode = config._old_bytecode


def pytest_collection_finish(session):
    if guard.events:
        raise pytest.UsageError(f"External access during collection: {guard.events}")


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item):
    # Even a broad except in the application must not turn external access green.
    if guard.events:
        violations = guard.events[:]
        guard.events.clear()
        pytest.fail(f"Offline boundary violated: {violations}")


@pytest.fixture
def offline_guard():
    return guard


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(key, str(home))
    for key in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.upper().startswith(("UPC_", "UNIPUS_", "WB_", "OPENAI_", "DEEPSEEK_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("WB_HELP", "0")

    from upc import secret, browser, page_rules
    from tools import study_ai, ui_server
    import playwright.sync_api
    import webbrowser

    for module in (secret, page_rules, study_ai, ui_server):
        monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(secret, "_SECRET_DIR", tmp_path / "state")
    for func in ("_protect", "_unprotect"):
        monkeypatch.setattr(secret, func, guard.forbid("DPAPI"))
    for module in (browser, playwright.sync_api):
        monkeypatch.setattr(module, "sync_playwright", guard.forbid("Playwright"))
    monkeypatch.setattr(webbrowser, "open", guard.forbid("browser"))
    monkeypatch.setattr(study_ai, "_wake_wb", guard.forbid("WorkBuddy"))
    for key in ("_LLM_SINGLETON", "_TRANS_CACHE", "_BANK_CACHE"):
        monkeypatch.setattr(study_ai, key, None)
    monkeypatch.setattr(page_rules, "_CACHE", None)
    for key in ("LOG_DIR", "STATE_DIR", "OUTPUT_DIR", "PREFS_FILE", "PORT_FILE",
                "REPORT_FILE", "PROGRESS_FILE", "RULES_FILE"):
        path = getattr(ui_server, key).relative_to(ROOT)
        monkeypatch.setattr(ui_server, key, tmp_path / path)

    rng = random.getstate()
    random.seed(20261212)
    guard.workspace = tmp_path.resolve()
    try:
        yield tmp_path
    finally:
        guard.workspace = None
        random.setstate(rng)
