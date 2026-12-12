"""User-visible results, lifecycle and simulated service failures."""
import io
import json
import ssl
import urllib.error
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from offline.contracts import require
from tools import ui_server as panel
from upc import browser, config, progress
from upc.llm import LLMClient


def test_preferences_round_trip():
    result = panel.save_prefs({"minutes": 33, "passes": 2, "book": "rw"})
    assert result["ok"]
    assert panel.load_prefs()["minutes"] == 33
    assert panel.load_prefs()["book"] == "rw"


def test_preference_save_failure(monkeypatch):
    before = panel.load_prefs()
    failed = Mock(side_effect=PermissionError("lock"))
    monkeypatch.setattr("os.replace", failed)
    result = panel.save_prefs({"minutes": 33})
    failed.assert_called_once()
    assert panel.load_prefs() == before
    require(not result["ok"], "reported successful save")


def test_missing_rule_key():
    panel.RULES_FILE.parent.mkdir()
    panel.RULES_FILE.write_bytes(b"version: 1\r\n")
    result = panel.update_rules({"ttl_days": 3})
    require(not result["ok"] or b"ttl_days: 3" in panel.RULES_FILE.read_bytes(),
            "rule was not written")


def test_edit_keeps_comments_and_crlf():
    panel.RULES_FILE.parent.mkdir()
    text = b"resume:\r\n  ttl_days: 7  # keep\r\n"
    panel.RULES_FILE.write_bytes(text)
    assert panel.update_rules({"ttl_days": 4})["ok"]
    assert panel.RULES_FILE.read_bytes() == text.replace(b"7", b"4")


def test_panel_rejects_duplicate_start(monkeypatch):
    process = Mock()
    process.poll.return_value = None
    monkeypatch.setattr(panel, "_proc", process)
    spawn = Mock()
    monkeypatch.setattr(panel.subprocess, "Popen", spawn)
    assert not panel.start_study({})["ok"]
    spawn.assert_not_called()


def test_stop_failure(monkeypatch):
    process = Mock(pid=10001)
    process.poll.return_value = None
    process.wait.side_effect = TimeoutError
    process.kill.side_effect = PermissionError
    process.terminate.side_effect = PermissionError
    monkeypatch.setattr(panel, "_proc", process)
    monkeypatch.setattr(panel.subprocess, "run", Mock(return_value=SimpleNamespace(returncode=1)))
    result = panel.stop_study()
    assert process.wait.called and process.poll() is None
    require(not result["ok"], "still running after stop")


def test_retired_worker_cannot_overwrite_new_status(monkeypatch):
    old, current = Mock(), Mock()
    old.wait.return_value = 9
    target = io.StringIO()
    monkeypatch.setattr(panel, "_proc", current)
    monkeypatch.setattr(panel, "_proc_rc", None)
    monkeypatch.setattr(panel, "_stdout_fp", target)
    panel._watch(old)
    require(panel._proc_rc is None and not target.getvalue(), "stale exit status or log")


def test_unknown_is_not_done():
    panel.REPORT_FILE.parent.mkdir()
    panel.REPORT_FILE.write_text(json.dumps({"tasks": [{}]}), encoding="utf-8")
    counts = panel.build_state()["report"]["status_dist"]
    require(counts.get("done", 0) == 0, "no status evidence")


def test_driver_stopped_after_failed_init(monkeypatch):
    cfg = config.load_config("config.yaml", strict=False)
    cfg.browser.mode = "attach"
    driver = Mock()
    driver.chromium.connect_over_cdp.side_effect = OSError("offline")
    monkeypatch.setattr(browser, "sync_playwright", lambda: SimpleNamespace(start=lambda: driver))
    with pytest.raises(SystemExit):
        browser.BrowserSession(cfg, Mock())
    driver.chromium.connect_over_cdp.assert_called_once()
    require(driver.stop.call_count == 1, "partially initialized driver was not released")


@pytest.mark.parametrize("owned", [False, True])
def test_browser_ownership_and_cleanup(owned):
    session = browser.BrowserSession.__new__(browser.BrowserSession)
    session._owned = owned
    session.pw, session.context, session.browser = Mock(), Mock(), Mock()
    session.save_state = Mock(side_effect=OSError("disk"))
    session.context.close.side_effect = OSError("cleanup")
    session.close()
    session.pw.stop.assert_called_once()
    assert session.browser.close.call_count == int(owned)
    assert session.context.close.call_count == int(owned)


@pytest.mark.parametrize("code, attempts", [(401, 1), (402, 1), (403, 1), (500, 3)])
def test_model_fatal_error_or_budget(monkeypatch, code, attempts):
    cfg = config.load_config("missing.yaml", strict=False)
    cfg.quiz.llm.update(enabled=True, api_key="offline", max_calls=3,
                        base_url="https://fixture.invalid")
    client = LLMClient(cfg, Mock())
    failure = urllib.error.HTTPError("https://fixture.invalid", code, "stub", {}, io.BytesIO())
    send = Mock(side_effect=failure)
    monkeypatch.setattr("urllib.request.urlopen", send)
    for _ in range(5):
        assert client.ask("fixture") is None
    assert send.call_count == client.calls == attempts
    assert bool(client.fatal) == (attempts == 1)


def test_timeout_keeps_unknown_without_page_evaluation():
    page = Mock()
    page.wait_for_function.side_effect = TimeoutError
    assert progress.micro_done(page, 0) is None
    page.evaluate.assert_not_called()


def test_tls_default_and_cancel_close_transport(monkeypatch):
    from upc import ws_duration

    factory = Mock()
    monkeypatch.setattr(ws_duration, "websocket", SimpleNamespace(WebSocket=factory))
    ws_duration.run("fixture", "placeholder", "demo", [], Mock(), stop_check=lambda: True)
    assert factory.call_args.kwargs["sslopt"]["cert_reqs"] == ssl.CERT_REQUIRED
    factory.return_value.close.assert_called_once()


def test_failed_refresh_must_not_claim_recovery(sandbox, monkeypatch):
    from tools import study_ai

    (sandbox / "tools").mkdir()
    (sandbox / "tools" / "api_run.py").touch()
    state = sandbox / "state"
    state.mkdir()
    stale = {"cookies": [{"name": "dummy", "value": "old", "domain": "fixture.invalid"}]}
    (state / "api_session.json").write_text(json.dumps(stale), encoding="utf-8")
    child = Mock(return_value=SimpleNamespace(returncode=1))
    monkeypatch.setattr("subprocess.run", child)
    session = Mock()
    result = study_ai._relogin_and_reinject(session, SimpleNamespace(state_dir=state), Mock())
    child.assert_called_once()
    require(not result and not session.context.add_cookies.called,
            "failed subprocess accepted stale session")


@pytest.mark.parametrize("updated", [True, False])
def test_refresh_needs_new_file(updated, monkeypatch, sandbox):
    from tools import study_ai
    (sandbox / "tools").mkdir()
    (sandbox / "tools/api_run.py").touch()
    target = sandbox / "api_session.json"
    def save():
        data = {"cookies": [{"name": "dummy", "value": "fixture", "domain": "fixture.invalid"}]}
        target.write_text(json.dumps(data), encoding="utf8")
    if not updated:
        save()
    def run(*args, **kwargs):
        if updated:
            save()
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr("subprocess.run", run)
    session = Mock()
    result = study_ai._relogin_and_reinject(session, SimpleNamespace(state_dir=sandbox), Mock())
    assert result is updated
    assert session.context.add_cookies.call_count == int(updated)


def test_cancel_during_browser_setup_releases_owned_objects(monkeypatch):
    driver = Mock()
    owned = driver.chromium.launch.return_value
    context = owned.new_context.return_value
    context.set_default_timeout.side_effect = KeyboardInterrupt
    monkeypatch.setattr(browser, "sync_playwright", lambda: SimpleNamespace(start=lambda: driver))
    cfg = config.load_config("config.yaml", strict=False)
    with pytest.raises(KeyboardInterrupt):
        browser.BrowserSession(cfg, Mock())
    context.close.assert_called_once()
    owned.close.assert_called_once()
    driver.stop.assert_called_once()


def test_wrong_section_cannot_be_edited():
    panel.RULES_FILE.parent.mkdir()
    source = b"other:\n  ttl_days: 7\nresume:\n  enabled: false\n"
    panel.RULES_FILE.write_bytes(source)
    assert not panel.update_rules({"ttl_days": 4})["ok"]
    assert panel.RULES_FILE.read_bytes() == source


def test_panel_local_origin_check():
    request = panel.Handler.__new__(panel.Handler)
    request.headers = {"Host": "localhost:8000", "Origin": "http://localhost:8000"}
    assert request._host_ok() and request._fetch_ok()
    request.headers["Origin"] = "http://localhost:9999"
    assert not request._fetch_ok()


def test_malformed_panel_body_cannot_start(monkeypatch):
    request = panel.Handler.__new__(panel.Handler)
    request.path = "/api/start"
    request.headers = {"Host": "127.0.0.1", "Content-Length": "1"}
    request.rfile = io.BytesIO(b"{")
    request._json = Mock()
    spawn = Mock()
    monkeypatch.setattr(panel, "start_study", spawn)
    request.do_POST()
    spawn.assert_not_called()
    assert request._json.call_args.args[1] == 400


def test_current_watcher_records_and_releases_log(monkeypatch):
    proc = Mock()
    proc.wait.return_value = 3
    target = io.StringIO()
    monkeypatch.setattr(panel, "_proc", proc)
    monkeypatch.setattr(panel, "_proc_rc", None)
    monkeypatch.setattr(panel, "_stdout_fp", target)
    panel._watch(proc)
    assert panel._proc_rc == 3 and target.closed


@pytest.mark.parametrize("source", ["asr", "tool"])
def test_media_requests_keep_verification(source):
    from tools import transcribe_audio
    from upc import asr
    pick = asr._pick_main if source == "asr" else transcribe_audio.pick_main
    fake = Mock()
    fake.head.return_value.headers = {"content-length": "1"}
    url = "https://fixture.invalid/sample"
    assert pick(fake, [url]) == (url, 1)
    assert fake.head.call_args.kwargs.get("verify", True) is True


def test_audio_download_closes_even_on_error(monkeypatch, sandbox):
    import requests
    from upc import asr
    mock = Mock(verify=True)
    mock.head.return_value.headers = {}
    mock.get.side_effect = OSError("offline")
    monkeypatch.setattr(requests, "Session", lambda: mock)
    monkeypatch.setattr(asr, "ROOT", sandbox)
    monkeypatch.setattr(asr, "_MEM", {})
    monkeypatch.setattr(asr, "load_cache", lambda: {})
    page = Mock()
    page.evaluate.return_value = ["https://fixture.invalid/sound"]
    assert asr.transcribe_leaf(page, Mock(), "id") == ""
    assert mock.verify and mock.get.call_args.kwargs.get("verify", True)
    mock.close.assert_called_once()


def test_browser_setup_failure_before_navigation(flow, monkeypatch):
    from upc import popups
    monkeypatch.setattr(popups, "PopupGuard", Mock(side_effect=RuntimeError("setup")))
    with pytest.raises(RuntimeError, match="setup"):
        flow.run()
    flow.session.close.assert_called_once()
