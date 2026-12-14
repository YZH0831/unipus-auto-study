"""Synthetic history markers, real snapshots and isolated CLI failure paths."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from unittest.mock import Mock

import pytest

from tools import study_ai as ai
from offline.test_ai import _submission
from upc import logutil, progress, runstate
from upc.runstate import RunState


def markers(folder, *keys):
    for key in keys:
        (folder / f"incomplete_{key}.json").write_bytes(b"{}")


@pytest.mark.parametrize("bad", [{"fails": "bad"}, {"fails": True}, {"fails": 1.5},
                                 {"fails": -1}, {"fails": {}}, None],
                         ids=["text", "boolean", "fraction", "negative", "mapping", "null-row"])
def test_invalid_history_is_atomic_and_blocks_startup(flow, bad):
    folder = flow.report.parent
    markers(folder, "a", "b", "c")
    original = {"leaves": {"b": bad}, "future": [4]}
    before = json.dumps(original).encode()
    flow.progress.write_bytes(before)
    log = Mock()
    state = RunState(flow.progress, log=log)
    snapshot = deepcopy(state.data)
    assert state.seed_fails_from_dumps(folder, log) is False
    assert flow.progress.read_bytes() == before and state.data == snapshot
    log.info.assert_not_called()
    assert flow.run() == 1
    flow.create.assert_not_called()
    assert not flow.report.exists()
    assert "历史" in str(logutil.setup_logging.return_value.error.call_args_list)


def test_import_once_keeps_existing_fields_and_ignores_directories(flow, monkeypatch):
    folder = flow.report.parent
    markers(folder, "x", "old", "high", "new_id", "")
    (folder / "incomplete_directory.json").mkdir()
    (folder / "other.json").write_bytes(b"{}")
    old = {"status": "submitted_subjective", "ts": 1, "name": "old", "future": True, "fails": "1"}
    high = {"fails": "4", "ts": 2}
    before = {"course": "demo", "items": [1], "micros": {"m": {"ts": 1}},
              "leaves": {"old": old, "high": high}}
    flow.progress.write_bytes(json.dumps(before).encode())
    state = RunState(flow.progress)
    write = Mock(wraps=runstate.replace_bytes)
    monkeypatch.setattr(runstate, "replace_bytes", write)
    log = Mock()
    assert state.seed_fails_from_dumps(folder, log) == 3
    first = flow.progress.read_bytes()
    data = json.loads(first)
    assert data == state.data
    assert set(data["leaves"]) == {"x", "old", "high", "new_id"}
    assert data["leaves"]["old"] == {**old, "fails": 2}
    assert not state.cached_status("old")
    assert data["leaves"]["high"] == high
    assert data["leaves"]["x"]["status"] == "incomplete"
    assert data["leaves"]["new_id"]["fails"] == 2
    for key in ("items", "micros", "course"):
        assert data[key] == before[key]
    assert state.seed_fails_from_dumps(folder, log) == 0
    assert first == flow.progress.read_bytes()
    write.assert_called_once()
    log.info.assert_called_once()


def test_scan_failure_after_first_marker_cannot_publish_partial_state(flow, monkeypatch):
    folder = flow.report.parent
    markers(folder, "x")
    state = RunState(flow.progress)
    log = Mock()
    scan = os.scandir

    @contextmanager
    def interrupted(path):
        with scan(path) as items:
            def broken():
                yield next(items)
                raise PermissionError("synthetic-private")
            yield broken()

    with monkeypatch.context() as m:
        m.setattr(os, "scandir", interrupted)
        result = state.seed_fails_from_dumps(folder, log)
    assert result is False and not state.data["leaves"] and not flow.progress.exists()
    assert "synthetic-private" not in str(log.method_calls)
    assert log.warning.called or log.error.called
    assert state.seed_fails_from_dumps(folder) == 1


@pytest.mark.parametrize("failure", ["lock", "replace"])
def test_failed_import_stops_before_session_and_can_restart(flow, monkeypatch, failure):
    markers(flow.report.parent, "x")
    flow.progress.write_bytes(b'{"leaves":{},"items":[1]}')
    before = flow.progress.read_bytes()
    with monkeypatch.context() as m:
        denied = Mock(side_effect=PermissionError("synthetic-private"))
        if failure == "lock":
            m.setattr(runstate, "_locked", denied)
        else:
            m.setattr(os, "replace", denied)
        assert flow.run() == 1
        denied.assert_called_once()
    flow.create.assert_not_called()
    assert flow.progress.read_bytes() == before and not flow.report.exists()
    assert not list(flow.progress.parent.glob(".write-*.tmp"))
    calls = str(logutil.setup_logging.return_value.method_calls)
    assert "已预置" not in calls and "synthetic-private" not in calls
    assert flow.run() == 0
    flow.create.assert_called_once()
    assert RunState(flow.progress).data["leaves"]["x"]["fails"] == 2


@pytest.mark.parametrize("committed", [False, True], ids=["before", "after"])
def test_cancel_resyncs_to_the_final_disk_snapshot(flow, monkeypatch, committed):
    markers(flow.report.parent, "x")
    flow.progress.write_bytes(b'{"leaves":{},"future":1}')
    state = RunState(flow.progress)
    replace = os.replace

    def cancel(src, dst):
        if committed:
            replace(src, dst)
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", cancel)
    with pytest.raises(KeyboardInterrupt):
        state.seed_fails_from_dumps(flow.report.parent)
    assert state.data == RunState(flow.progress).data
    assert ("x" in state.data["leaves"]) is committed
    assert not list(flow.progress.parent.glob(".write-*.tmp"))


def test_concurrent_imports_apply_once_and_keep_peer_changes(flow):
    folder = flow.report.parent
    markers(folder, "x", "y", "z")
    writers = [RunState(flow.progress) for _ in range(3)]
    peer = RunState(flow.progress)
    peer.mark("peer", "needs_manual")
    for _ in range(3):
        peer.count_fail("x")
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda s: s.seed_fails_from_dumps(folder), writers))
    assert sorted(results) == [0, 0, 2]
    final = RunState(flow.progress)
    assert final.cached_status("peer") == "needs_manual"
    assert final.data["leaves"]["x"]["fails"] == 3
    assert all(s.data == final.data for s in writers)


def test_missing_directory_and_disabled_resume_are_noops(flow, monkeypatch):
    markers(flow.report.parent, "x")
    lock = Mock(side_effect=AssertionError("unexpected lock"))
    monkeypatch.setattr(runstate, "_locked", lock)
    assert RunState(flow.progress, enabled=False).seed_fails_from_dumps(flow.report.parent) == 0
    assert RunState(flow.progress).seed_fails_from_dumps(flow.report.parent / "missing") == 0
    lock.assert_not_called()
    assert not flow.progress.exists()


def test_retry_record_failure_keeps_task_result_and_stops(flow, monkeypatch):
    monkeypatch.setattr(progress, "micro_done", Mock(return_value=False))
    monkeypatch.setattr(progress, "count_done", Mock(return_value=0))
    monkeypatch.setattr(progress, "verify", Mock(return_value=(0, 0)))
    save = runstate.replace_bytes

    def deny_retry(path, raw):
        if json.loads(raw).get("micros"):
            raise PermissionError("synthetic-private")
        save(path, raw)

    monkeypatch.setattr(runstate, "replace_bytes", deny_retry)
    assert flow.run("--verify", "--passes", "2") == 1
    data = json.loads(flow.report.read_bytes())
    row, = data["tasks"]
    assert data["aborted"] and data["done"] == 1
    assert row["status"] == "done" and row["retried_real"] and row["persistence_failed"]
    assert row["retry_persistence_failed"]
    state = RunState(flow.progress)
    assert state.data["leaves"]["0"]["status"] == "done" and not state.burned_count
    assert "已记账" not in str(logutil.setup_logging.return_value.info.call_args_list)
    flow.quiz.assert_called_once()
    flow.session.close.assert_called_once()
    ai._open_leaf.assert_called_once()


@pytest.mark.parametrize("exists", [False, True], ids=["new", "previous"])
def test_incomplete_marker_is_published_atomically(sandbox, monkeypatch, exists):
    folder = sandbox / "output"
    folder.mkdir()
    path = folder / "incomplete_x.json"
    if exists:
        path.write_bytes(b'{"keep":1}')
    log = Mock()
    with monkeypatch.context() as m:
        m.setattr(os, "replace", Mock(side_effect=PermissionError("synthetic-private")))
        assert _submission(m, "incomplete", log=log)["incomplete"]
    assert path.exists() == exists
    if exists:
        assert path.read_bytes() == b'{"keep":1}'
    assert "现场已留存" not in str(log.method_calls)
    assert "现场未保存" in str(log.warning.call_args_list)
    assert "synthetic-private" not in str(log.method_calls)
    assert not list(folder.glob(".write-*.tmp"))
    assert _submission(monkeypatch, "incomplete", log=log)["incomplete"]
    assert json.loads(path.read_bytes()) == {}
    assert "现场已留存" in str(log.info.call_args_list)


def test_empty_import_avoids_extra_lock_and_keeps_legacy_names(flow, monkeypatch):
    folder = flow.report.parent
    (folder / "other.json").write_bytes(b"{}")
    state = RunState(flow.progress)
    with monkeypatch.context() as m:
        m.setattr(runstate, "_locked", Mock(side_effect=AssertionError("empty import")))
        assert state.seed_fails_from_dumps(folder) == 0
    markers(folder, "legacy.1", "旧记录")
    assert state.seed_fails_from_dumps(folder) == 2
    assert set(state.data["leaves"]) == {"legacy.1", "旧记录"}


def test_scan_denied_without_logger_returns_failure(flow, monkeypatch):
    state = RunState(flow.progress)
    with monkeypatch.context() as m:
        m.setattr(os, "scandir", Mock(side_effect=PermissionError))
        assert state.seed_fails_from_dumps(flow.report.parent) is False
    assert not flow.progress.exists()


def test_marker_writer_does_not_create_subdirectories(sandbox, monkeypatch):
    log = Mock()
    result = _submission(monkeypatch, "incomplete", log=log, leaf_id="a/b")
    assert result["incomplete"]
    assert not (sandbox / "output" / "incomplete_a").exists()
    assert "现场未保存" in str(log.warning.call_args_list)


@pytest.mark.parametrize("enabled", [True, False], ids=["saved", "disabled"])
def test_retry_record_success_or_disabled_keeps_going(flow, monkeypatch, enabled):
    monkeypatch.setitem(ai.load_page_rules()["resume"], "enabled", enabled)
    monkeypatch.setattr(progress, "micro_done", Mock(return_value=False))
    monkeypatch.setattr(progress, "count_done", Mock(return_value=0))
    monkeypatch.setattr(progress, "verify", Mock(return_value=(0, 0)))
    assert flow.run("--verify") == 0
    data = json.loads(flow.report.read_bytes())
    assert data["done"] == 3 and not data["aborted"]
    assert all(t["retried_real"] and "persistence_failed" not in t for t in data["tasks"])
    assert ("已记账" in str(logutil.setup_logging.return_value.info.call_args_list)) is enabled
    assert flow.progress.exists() is enabled
    if enabled:
        assert RunState(flow.progress).burned_count == 3
    flow.session.close.assert_called_once()
