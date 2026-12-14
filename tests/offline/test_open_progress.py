"""Progress failures must stop dispatch before navigation recovery or another pass."""
import json
import os
import sys
from unittest.mock import Mock

import pytest

from tools import study_ai as ai
from upc import logutil, runstate


def _report(flow):
    return json.loads(flow.report.read_bytes())


def test_open_failure_denied_once_stops_then_can_restart(flow, monkeypatch):
    flow.progress.write_bytes(b'{"leaves":{"0":{"status":"incomplete","fails":"2"}},"extra":7}')
    before = flow.progress.read_bytes()
    replace = os.replace
    attempts = []

    def deny_once(src, dst):
        if dst == flow.progress:
            attempts.append(dst)
            if len(attempts) == 1:
                raise PermissionError("synthetic-private-text")
        replace(src, dst)

    monkeypatch.setattr(os, "replace", deny_once)
    ai._open_leaf.side_effect = lambda *a, **kw: ai._open_leaf.call_count > 1
    assert flow.run("--passes", "2") == 1
    data = _report(flow)
    assert data["aborted"] and data["done"] == data["unconfirmed_count"] == 0
    assert data["tasks"] == [{**flow.leaves[0], "status": "open_failed", "persistence_failed": True}]
    assert not data["incomplete"] and not data["needs_manual"]
    assert attempts == [flow.progress] and flow.progress.read_bytes() == before
    assert not list(flow.progress.parent.glob(".write-*.tmp"))
    ai._open_leaf.assert_called_once()
    flow.quiz.assert_not_called()
    ai._play_media.assert_not_called()
    ai._dwell.assert_not_called()
    flow.session.close.assert_called_once()
    log = logutil.setup_logging.return_value
    assert "进度未保存" in str(log.error.call_args_list)
    assert "synthetic-private-text" not in str(log.method_calls)

    assert flow.run() == 0
    assert flow.session.close.call_count == 2
    assert flow.quiz.call_count == 3
    assert _report(flow)["done"] == 3 and not _report(flow)["aborted"]
    saved = json.loads(flow.progress.read_bytes())
    assert saved["extra"] == 7 and saved["leaves"]["0"]["fails"] == 2


def test_third_open_failure_cannot_trigger_relogin_after_write_error(flow, monkeypatch):
    ai._open_leaf.return_value = False
    write = runstate.replace_bytes

    def deny_third(path, raw):
        if "2" in json.loads(raw)["leaves"]:
            raise PermissionError
        write(path, raw)

    monkeypatch.setattr(runstate, "replace_bytes", deny_third)
    assert flow.run() == 1
    flow.heal.assert_not_called()
    flow.session.close.assert_called_once()
    data = _report(flow)
    assert data["aborted"] and data["done"] == 0
    assert [t["status"] for t in data["tasks"]] == ["open_failed"] * 3
    assert [t.get("persistence_failed") for t in data["tasks"]] == [None, None, True]
    assert set(json.loads(flow.progress.read_bytes())["leaves"]) == {"0", "1"}


def test_cli_lock_error_after_completed_item(flow, monkeypatch):
    ai._open_leaf.side_effect = [True, False, True]
    lock = runstate._locked

    def deny_second(path):
        if path.exists():
            raise PermissionError
        return lock(path)

    monkeypatch.setattr(runstate, "_locked", deny_second)
    wake = Mock()
    monkeypatch.setattr(ai, "_wake_wb", wake)
    monkeypatch.setattr(sys, "argv", ["study_ai.py", "--passes", "1", "--no-verify"])
    assert ai._run_cli() == 1
    assert ai._open_leaf.call_count == 2
    flow.quiz.assert_called_once()
    flow.session.close.assert_called_once()
    wake.assert_called_once()
    data = _report(flow)
    assert data["aborted"] and data["done"] == 1
    first, second = data["tasks"]
    assert first["status"] == "done" and "persistence_failed" not in first
    assert second["status"] == "open_failed" and second["persistence_failed"]
    assert set(json.loads(flow.progress.read_bytes())["leaves"]) == {"0"}


@pytest.mark.parametrize("raw", [b"{", b'{"leaves":{"0":{"fails":{"n":2}}}}',
                                  b'{"leaves":{"0":{"fails":1.5}}}'],
                         ids=["partial", "mapping-count", "fraction-count"])
def test_invalid_progress_stops_without_overwrite(flow, raw):
    flow.progress.write_bytes(raw)
    ai._open_leaf.return_value = False
    assert flow.run() == 1
    assert flow.progress.read_bytes() == raw
    data = _report(flow)
    row, = data["tasks"]
    assert data["aborted"] and row["status"] == "open_failed" and row["persistence_failed"]
    flow.session.close.assert_called_once()


@pytest.mark.parametrize("enabled", [True, False], ids=["saved", "disabled"])
def test_recorded_or_disabled_open_failure_continues(flow, monkeypatch, enabled):
    monkeypatch.setitem(ai.load_page_rules()["resume"], "enabled", enabled)
    ai._open_leaf.side_effect = [False, True, True]
    assert flow.run() == 0
    data = _report(flow)
    assert data["done"] == 2 and not data["aborted"]
    assert data["tasks"][0] == {**flow.leaves[0], "status": "open_failed"}
    assert flow.quiz.call_count == 2
    flow.session.close.assert_called_once()
    if enabled:
        row = json.loads(flow.progress.read_bytes())["leaves"]["0"]
        assert row["status"] == "failed" and "fails" not in row
    else:
        assert not flow.progress.exists() and not flow.progress.with_suffix(".json.lock").exists()


def test_progress_and_report_replacement_denied(flow, monkeypatch):
    flow.report.write_bytes(b"previous")
    ai._open_leaf.return_value = False
    monkeypatch.setattr(os, "replace", Mock(side_effect=PermissionError))
    assert flow.run("--passes", "2") == 1
    assert flow.report.read_bytes() == b"previous" and not flow.progress.exists()
    ai._open_leaf.assert_called_once()
    flow.session.close.assert_called_once()
    assert not list(flow.report.parent.glob(".write-*.tmp"))
    errors = str(logutil.setup_logging.return_value.error.call_args_list)
    assert "进度未保存" in errors and "运行报告保存失败" in errors


@pytest.mark.parametrize("prior,expected", [(0, None), ("0", 0), (" 2 ", 2), (2, 2)],
                         ids=["zero", "legacy-zero", "legacy-spaces", "integer"])
def test_open_does_not_increment_existing_count(flow, prior, expected):
    del flow.leaves[1:]
    flow.progress.write_bytes(json.dumps({"leaves": {"0": {"fails": prior}}}).encode())
    ai._open_leaf.return_value = False
    assert flow.run() == 0
    row = json.loads(flow.progress.read_bytes())["leaves"]["0"]
    assert row["status"] == "failed" and row.get("fails") == expected
    assert ("fails" in row) == (expected is not None)


def test_cancel_during_open_progress_replace(flow, monkeypatch):
    ai._open_leaf.return_value = False
    flow.progress.write_bytes(b'{"leaves":{}}')
    wake = Mock()
    monkeypatch.setattr(ai, "_wake_wb", wake)
    monkeypatch.setattr(sys, "argv", ["study_ai.py", "--passes", "2", "--no-verify"])
    monkeypatch.setattr(os, "replace", Mock(side_effect=KeyboardInterrupt))
    assert ai._run_cli() == 130
    assert flow.progress.read_bytes() == b'{"leaves":{}}'
    assert not list(flow.progress.parent.glob(".write-*.tmp"))
    ai._open_leaf.assert_called_once()
    flow.session.close.assert_called_once()
    wake.assert_not_called()
