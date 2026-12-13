"""One failed task must publish one final snapshot, including at the manual threshold."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools import study_ai as ai
from upc import logutil, progress, runstate
from upc.runstate import RunState


def _seed(flow, prior):
    snapshot = {
        "course": "demo", "items": [1], "future": {"v": 2},
        "micros": {"m": {"ts": 10}},
        "leaves": {"0": {"status": "incomplete", "fails": prior, "ts": 80, "extension": "preserve"},
                   "other": {"status": "done", "ts": 70}},
    }
    flow.progress.write_text(json.dumps(snapshot), encoding="utf-8")
    flow.quiz.return_value = {"incomplete": True}
    return snapshot


@pytest.mark.parametrize("prior", [0, 1, 2, 3])
def test_single_failure_snapshot(flow, monkeypatch, prior):
    del flow.leaves[1:]
    seed = _seed(flow, prior)
    snapshots = []
    replace = runstate.replace_bytes

    def observe(path, raw):
        replace(path, raw)
        row = json.loads(path.read_bytes())["leaves"]["0"]
        snapshots.append((row["status"], row["fails"]))

    monkeypatch.setattr(runstate, "replace_bytes", observe)
    assert flow.run() == 0
    data = json.loads(flow.report.read_bytes())
    expected = "needs_manual" if prior >= 2 else "incomplete"
    assert data["done"] == 1 and not data["aborted"]
    assert data["tasks"][0]["status"] == expected
    assert data[expected] == ["Item 0"]
    assert ai._dwell.call_count == int(prior < 2)
    assert snapshots == [(expected, prior + 1)]
    current = json.loads(flow.progress.read_bytes())
    assert current["leaves"]["0"]["extension"] == "preserve"
    assert current["leaves"]["other"] == seed["leaves"]["other"]
    for key in ("items", "course", "future", "micros"):
        assert current[key] == seed[key]


def test_transient_write_failure_aborts_once(flow, monkeypatch):
    _seed(flow, 2)
    before = flow.progress.read_bytes()
    replace = os.replace
    attempts = []

    def fail_once(src, dst):
        if dst == flow.progress:
            attempts.append(dst)
            if len(attempts) == 1:
                raise PermissionError("synthetic")
        replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_once)
    monkeypatch.setattr(progress, "micro_done", Mock(return_value=False))
    monkeypatch.setattr(progress, "count_done", Mock(return_value=0))
    monkeypatch.setattr(progress, "verify", Mock(return_value=(0, 0)))
    assert flow.run("--verify", "--passes", "2") == 1
    data = json.loads(flow.report.read_bytes())
    assert data["aborted"] and data["done"] == 1
    assert data["incomplete"] == ["Item 0"] and not data["needs_manual"]
    assert data["tasks"][0].get("persistence_failed") is True
    assert len(attempts) == 1 and flow.progress.read_bytes() == before
    assert not list(flow.progress.parent.glob(".write-*.tmp"))
    messages = str(logutil.setup_logging.return_value.method_calls)
    assert "失败次数未能保存" in messages
    assert "下轮会重试" not in messages and "已标记为需手动完成" not in messages
    flow.quiz.assert_called_once()
    ai._play_media.assert_called_once()
    ai._dwell.assert_called_once()
    flow.session.close.assert_called_once()


def test_interleaved_writer_not_reverted_during_dwell(flow, monkeypatch):
    del flow.leaves[1:]
    _seed(flow, 0)
    peer = RunState(flow.progress)

    def interleave(*args):
        assert RunState(flow.progress).data["leaves"]["0"]["fails"] == 1
        peer.mark("0", "submitted_subjective", "peer")

    monkeypatch.setattr(ai, "_dwell", interleave)
    assert flow.run() == 0
    assert RunState(flow.progress).cached_status("0") == "submitted_subjective"
    assert json.loads(flow.report.read_bytes())["tasks"][0]["status"] == "incomplete"


def test_interrupted_third_strike_is_already_manual(flow, monkeypatch):
    _seed(flow, 2)
    real = RunState._save

    def interrupt(state):
        real(state)
        raise KeyboardInterrupt

    monkeypatch.setattr(RunState, "_save", interrupt)
    with pytest.raises(KeyboardInterrupt):
        flow.run()
    flow.session.close.assert_called_once()
    assert not flow.report.exists()
    assert RunState(flow.progress).cached_status("0") == "needs_manual"


def test_disabled_progress_counts_only_in_this_run(flow, monkeypatch):
    del flow.leaves[1:]
    rules = ai.load_page_rules()
    monkeypatch.setitem(rules["resume"], "enabled", False)
    flow.quiz.return_value = {"incomplete": True}
    assert flow.run("--passes", "3") == 0
    assert json.loads(flow.report.read_bytes())["needs_manual"] == ["Item 0"]
    assert flow.run() == 0
    assert json.loads(flow.report.read_bytes())["incomplete"] == ["Item 0"]
    assert not flow.progress.exists()
    assert not flow.progress.with_suffix(".json.lock").exists()


def test_legacy_count_fail_remains_count_only(sandbox, monkeypatch):
    monkeypatch.setattr(runstate, "time", SimpleNamespace(time=lambda: 100))
    state = RunState(sandbox / "test.json")
    assert [state.count_fail("x") for _ in range(3)] == [1, 2, 3]
    assert state.data["leaves"]["x"]["status"] == "incomplete"
    assert not state.cached_status("x")
    assert state.count_fail("other", "name") == 1
    assert state.count_fail("other") == 2
    assert state.data["leaves"]["other"]["name"] == "name"
    monkeypatch.setattr(runstate, "_locked", Mock(side_effect=PermissionError))
    assert state.count_fail("x") is False


def test_threshold_with_concurrent_writers(sandbox):
    path = sandbox / "progress.json"
    writers = [RunState(path) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        updates = list(pool.map(lambda state: state.record_quiz_failure("x"), writers))
    assert sorted((u.count, u.manual) for u in updates) == [
        (1, False), (2, False), (3, True), (4, True)]
    state = RunState(path)
    assert state.data["leaves"]["x"]["fails"] == 4
    assert state.cached_status("x") == "needs_manual"


def test_lock_failure_keeps_previous_snapshot(flow, monkeypatch):
    _seed(flow, 2)
    before = flow.progress.read_bytes()
    state = RunState(flow.progress)
    write = Mock()
    monkeypatch.setattr(runstate, "_locked", Mock(side_effect=PermissionError))
    monkeypatch.setattr(runstate, "replace_bytes", write)
    assert state.record_quiz_failure("0") is None
    assert not state.cached_status("0")
    assert flow.progress.read_bytes() == before
    write.assert_not_called()


@pytest.mark.parametrize("prior", [-1, True, {}, 1.5, "bad"], ids=["negative", "bool", "map", "fraction", "text"])
def test_invalid_count_preserves_snapshot(flow, prior):
    _seed(flow, prior)
    before = flow.progress.read_bytes()
    assert flow.run() == 1
    data = json.loads(flow.report.read_bytes())
    assert data["aborted"] and data["tasks"][0]["persistence_failed"]
    assert flow.progress.read_bytes() == before
    flow.quiz.assert_called_once()
    flow.session.close.assert_called_once()


def test_manual_cache_and_explicit_retry(flow):
    del flow.leaves[1:]
    _seed(flow, "2")
    assert flow.run("--passes", "2") == 0
    flow.quiz.assert_called_once()
    assert json.loads(flow.report.read_bytes())["tasks"][0]["status"] == "skipped_needs_manual"
    assert flow.run("--retry-manual") == 0
    assert flow.quiz.call_count == 2
    row = json.loads(flow.progress.read_bytes())["leaves"]["0"]
    assert row["fails"] == 4 and row["status"] == "needs_manual"
