"""Only synthetic files in the existing offline sandbox."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from offline.test_ai import _submission
from tools import study_ai as ai
from upc import decrypt

# flow normally replaces these two functions. Exercise the real ones for storage tests.
load_bank = ai._load_bank
handle_quiz = ai._handle_quiz


@pytest.fixture
def bank(sandbox):
    path = sandbox / "data" / "answer_bank.json"
    path.parent.mkdir()
    path.write_bytes(b'{"old":{"score":0.5,"letters":["fixture"],"extra":{"keep":1}}}')
    return path


def test_roundtrip_detaches_nested_input(bank):
    original = deepcopy(load_bank())
    blocks, groups = [["sample"]], [["group"]]
    ai._save_bank("new", ["示例"], 0, groups, blocks)
    actual = json.loads(bank.read_bytes())
    assert actual == {**original, "new": {"letters": ["示例"], "score": 0,
                                         "groups": groups, "blocks": blocks}}
    blocks[0].clear()
    groups.clear()
    assert load_bank() == actual


def test_first_save_creates_directory(sandbox):
    ai._save_bank(7, [], None)
    assert json.loads(ai._bank_path().read_bytes()) == load_bank() == {
        "7": {"letters": [], "groups": [], "score": None}}


def test_failed_encoding_cannot_leak_into_later_save(bank):
    old_bytes = bank.read_bytes()
    old_view = load_bank()
    expected = deepcopy(old_view)
    ai._save_bank("bad", [], object())
    assert bank.read_bytes() == old_bytes and old_view == expected
    ai._save_bank("later", [], 0)
    assert set(json.loads(bank.read_bytes())) == {"old", "later"}
    assert load_bank() == json.loads(bank.read_bytes())


@pytest.mark.parametrize("problem", [PermissionError, KeyboardInterrupt], ids=["denied", "cancel"])
def test_atomic_replace_failure(bank, monkeypatch, problem):
    before = bank.read_bytes()
    snapshot = load_bank()
    expected = deepcopy(snapshot)

    def stop(src, dest):
        assert dest == bank and src.parent == bank.parent
        assert "new" in json.loads(src.read_bytes())
        assert bank.read_bytes() == before and snapshot == expected
        raise problem("synthetic-private-text")

    replace = Mock(side_effect=stop)
    with monkeypatch.context() as m:
        m.setattr(os, "replace", replace)
        if problem == KeyboardInterrupt:
            with pytest.raises(KeyboardInterrupt):
                ai._save_bank("new", [], 1)
        else:
            ai._save_bank("new", [], 1)
    replace.assert_called_once()
    assert bank.read_bytes() == before and load_bank() == expected
    assert not list(bank.parent.glob(".write-*.tmp"))
    ai._save_bank("later", [], 0)
    assert set(json.loads(bank.read_bytes())) == {"old", "later"}


@pytest.mark.parametrize("raw", [b"{", b"[]", b"null", b"\xff", b'{"old":12}'],
                         ids=["partial", "array", "null", "encoding", "record"])
def test_unusable_bank_is_not_an_empty_writable_bank(bank, raw):
    bank.write_bytes(raw)
    assert load_bank() == {}
    ai._save_bank("new", [], 1)
    assert bank.read_bytes() == raw
    bank.write_bytes(b'{"repaired":{}}')
    assert load_bank() == {"repaired": {}}


def test_transient_read_error_does_not_erase_bank(bank, monkeypatch):
    before = bank.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", Mock(side_effect=PermissionError("synthetic")))
        assert load_bank() == {}
        ai._save_bank("new", [], 1)
    assert bank.read_bytes() == before
    assert load_bank() == json.loads(before)


def test_peer_write_survives_stale_cache(bank):
    before = deepcopy(load_bank())
    bank.write_text(json.dumps({**before, "peer": {"extra": 3}}), encoding="utf-8")
    ai._save_bank("new", [], 0)
    assert set(json.loads(bank.read_bytes())) == {"old", "peer", "new"}
    assert load_bank() == json.loads(bank.read_bytes())


def test_concurrent_writers_keep_each_record(bank):
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda i: ai._save_bank(str(i), [], 0), range(3)))
    assert set(json.loads(bank.read_bytes())) == {"old", "0", "1", "2"}
    assert load_bank() == json.loads(bank.read_bytes())


def test_equal_record_does_not_rewrite(bank, monkeypatch):
    ai._save_bank("x", ["sample"], 1)
    writes = Mock()
    monkeypatch.setattr(ai, "replace_bytes", writes)
    monkeypatch.setattr(Path, "write_text", writes)
    ai._save_bank("x", ["sample"], 1)
    writes.assert_not_called()
    assert load_bank() == json.loads(bank.read_bytes())


def test_lock_failure_cannot_commit(bank, monkeypatch):
    before = bank.read_bytes()
    replace = Mock()
    monkeypatch.setattr(ai, "locked_file", Mock(side_effect=PermissionError))
    monkeypatch.setattr(ai, "replace_bytes", replace)
    assert ai._save_bank("new", [], 1) is ai._BankSave.FAILED
    replace.assert_not_called()
    assert bank.read_bytes() == before and load_bank() == json.loads(before)


def test_same_score_comparison_preserves_json_types(bank):
    bank.write_bytes(b'{"x":{"letters":[],"score":true,"groups":[]}}')
    ai._save_bank("x", [], 1)
    assert type(json.loads(bank.read_bytes())["x"]["score"]) is int


@pytest.mark.parametrize("score,old,letters,blocks,flat,stored", [
    (None, {"score": 0}, [], [["a"], ["b"]], [], 0),
    (0.75, {"score": 0.5, "letters": ["old"]}, ["a"], [], ["a"], 0.75),
    (1, {"score": 1, "blocks": [["old"]]}, [], [["b"]], ["b"], 1),
], ids=["empty-record", "higher-score", "full-score"])
def test_store_preserves_existing_write_rules(bank, score, old, letters, blocks, flat, stored):
    bank.write_bytes(json.dumps({"x": old}).encode())
    assert ai._store_bank_result("x", letters, blocks, score) is ai._BankSave.WRITTEN
    expected = {"letters": flat, "score": stored, "groups": []}
    if blocks:
        expected["blocks"] = blocks
    assert json.loads(bank.read_bytes()) == load_bank() == {"x": expected}


def test_cancellation_after_replace_reloads_disk(bank, monkeypatch):
    before = load_bank()
    replace = os.replace

    def stop_after_commit(src, dst):
        replace(src, dst)
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", stop_after_commit)
    with pytest.raises(KeyboardInterrupt):
        ai._save_bank("new", [], 0)
    assert "new" not in before
    assert "new" in load_bank() and load_bank() == json.loads(bank.read_bytes())
    assert not list(bank.parent.glob(".write-*.tmp"))


def test_new_main_refreshes_bank(flow, bank, monkeypatch):
    monkeypatch.setattr(ai, "_load_bank", load_bank)
    assert flow.run("--plan") == 0
    assert "old" in load_bank()
    bank.write_bytes(b'{"other":{}}')
    assert flow.run("--plan") == 0
    assert load_bank() == {"other": {}}


@pytest.mark.parametrize("mode", ["conflict", "bad-score", "unchanged", "skip"])
def test_local_cache_problems_do_not_override_receipt(bank, monkeypatch, mode):
    if mode == "conflict":
        assert "x" not in load_bank()
    record = {"letters": ["sample"], "groups": [], "blocks": [["sample"]],
              "score": "invalid" if mode == "bad-score" else 1}
    bank.write_text(json.dumps({"x": record}), encoding="utf8")
    before = bank.read_bytes()
    commit, log = Mock(), Mock()
    monkeypatch.setattr(ai, "replace_bytes", commit)
    monkeypatch.setattr(decrypt, "parse_answers", Mock(return_value=[]))
    monkeypatch.setattr(decrypt, "first_answer_list", Mock(return_value=[]))
    monkeypatch.setattr(decrypt, "parse_answer_blocks", Mock(return_value=[["sample"]]))
    score = 1 if mode == "unchanged" else 0.5
    result = _submission(monkeypatch, "confirmed", data={"record_grade": {"scorePct": score}}, log=log)
    commit.assert_not_called()
    assert result["submission_status"] == "confirmed" and result["subjective_accepted"]
    assert bank.read_bytes() == before and load_bank() == json.loads(before)
    assert "已写入题库" not in str(log.method_calls)
    assert result.get("bank_save_failed", False) == (mode in ("bad-score", "conflict"))
    if mode == "conflict":
        assert "同一记录已被修改" in str(log.warning.call_args_list)


@pytest.mark.parametrize("failure", [False, True], ids=["saved", "failed"])
def test_local_save_does_not_change_confirmed_result(flow, bank, monkeypatch, failure):
    before = bank.read_bytes()
    log = Mock()
    with monkeypatch.context() as m:
        m.setattr(ai, "_handle_quiz", handle_quiz)
        m.setattr(ai, "_load_bank", load_bank)
        m.setattr(decrypt, "parse_answers", Mock(return_value=[]))
        m.setattr(decrypt, "first_answer_list", Mock(return_value=[]))
        m.setattr(decrypt, "parse_answer_blocks", Mock(return_value=[["sample"]]))
        if failure:
            error = PermissionError("synthetic-private-text")
            m.setattr(os, "replace", Mock(side_effect=error))
            m.setattr(Path, "write_text", Mock(side_effect=error))
        result = _submission(m, "confirmed", data={"record_grade": {"scorePct": 0.5}}, log=log)
    assert result["submission_status"] == "confirmed" and result["subjective_accepted"]
    messages = str(log.method_calls)
    assert ("已写入题库" in messages) is (not failure)
    assert "synthetic-private-text" not in messages
    if failure:
        assert "题库未保存" in str(log.warning.call_args_list)
        assert "第二遍按题库" not in messages
        assert bank.read_bytes() == before and "x" not in load_bank()
    else:
        assert "x" in json.loads(bank.read_bytes()) and "bank_save_failed" not in result
    flow.leaves[:] = [dict(flow.leaves[0], id="x")]
    flow.quiz.return_value = result
    assert flow.run() == 0
    flow.quiz.assert_called_once()
    flow.session.close.assert_called_once()
    data = json.loads(flow.report.read_bytes())
    row, = data["tasks"]
    assert row["status"] == "submitted_subjective" and not data["aborted"]
    assert row["quiz"].get("bank_save_failed", False) is failure
    assert "persistence_failed" not in row
    assert json.loads(flow.progress.read_bytes())["leaves"]["x"]["status"] == row["status"]
