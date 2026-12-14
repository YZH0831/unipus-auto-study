"""Interactive selection through the CLI, with no real session or task actions."""
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
from upc import logutil
from upc.menu import Leaf
from upc.report import Report
from upc.runner import Runner


@pytest.fixture
def pick(sandbox, monkeypatch):
    session, log, prompt = Mock(), Mock(), Mock()
    leaves = [Leaf(str(i), "Example", unit=u)
              for i, u in enumerate(("One", "Two", "One", ""))]
    progress = sandbox / "state" / "progress.json"
    progress.parent.mkdir()
    progress.write_bytes(b'{"course":"old","items":[1],"leaves":{}}')

    def bootstrap(runner):
        runner.session = session
        runner._execute = Mock(wraps=runner._execute)
        runner._summary = Mock(wraps=runner._summary)
        runner._try_save_tree = Mock(wraps=runner._try_save_tree)
        pick_run.runner = runner

    def pick_run(*args, config="{}"):
        path = sandbox / "config.yaml"
        path.write_text(config, encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["main.py", "--config", str(path), *args])
        return main.main()

    monkeypatch.setattr(logutil, "setup_logging", Mock(return_value=log))
    monkeypatch.setattr("builtins.input", prompt)
    monkeypatch.setattr(Runner, "_bootstrap", bootstrap)
    monkeypatch.setattr(Runner, "_enter_course", Mock(return_value=True))
    monkeypatch.setattr(Runner, "_scan", Mock(return_value=leaves))
    monkeypatch.setattr(Runner, "_plan_budget", Mock())
    monkeypatch.setattr(Runner, "_process_leaf", Mock(side_effect=lambda leaf: setattr(leaf, "status", "done")))
    return SimpleNamespace(run=pick_run, prompt=prompt, session=session, log=log,
                           leaves=leaves, progress=progress, output=sandbox / "output")


@pytest.mark.parametrize("source", ["cli", "config"])
def test_ctrl_c_cancels_before_execution(pick, source):
    before = pick.progress.read_bytes()
    pick.prompt.side_effect = KeyboardInterrupt
    if source == "cli":
        code = pick.run("--pick")
    else:
        code = pick.run(config="course:\n  pick_interactively: true\n")
    runner = pick.run.runner
    pick.prompt.assert_called_once()
    pick.session.close.assert_called_once()
    assert (code, runner._execute.call_count, runner._process_leaf.call_count,
            runner._try_save_tree.call_count) == (130, 0, 0, 0)
    runner._plan_budget.assert_not_called()
    runner._summary.assert_not_called()
    assert all(leaf.status == "pending" for leaf in pick.leaves)
    assert pick.progress.read_bytes() == before
    assert not pick.progress.with_suffix(".json.lock").exists()
    assert "Ctrl+C" in str(pick.log.warning.call_args_list)
    report, = pick.output.glob("report_*.json")
    data = json.loads(report.read_bytes())
    assert data["items"] == [] and data["counts"]["total"] == data["counts"]["done"] == 0
    assert len(data["notes"]) == 1
    note = data["notes"][0]["text"]
    assert "Ctrl+C" in note and "取消" in note
    assert note in report.with_suffix(".md").read_text(encoding="utf-8")


def test_ctrl_c_survives_report_error(pick, monkeypatch):
    pick.prompt.side_effect = KeyboardInterrupt
    save = Mock(side_effect=OSError("synthetic-private-detail"))
    monkeypatch.setattr(Report, "save", save)
    assert pick.run("--pick") == 130
    save.assert_called_once()
    pick.run.runner._execute.assert_not_called()
    pick.session.close.assert_called_once()
    warnings = str(pick.log.warning.call_args_list)
    assert "OSError" in warnings and "synthetic-private-detail" not in warnings


def test_interrupt_during_execution_preserves_partial_progress(pick):
    pick.prompt.return_value = "1"

    def process(leaf):
        if leaf.uid == "2":
            raise KeyboardInterrupt
        leaf.status = "done"

    Runner._process_leaf.side_effect = process
    assert pick.run("--pick") == 130
    pick.session.close.assert_called_once()
    pick.run.runner._try_save_tree.assert_called_once()
    report, = pick.output.glob("report_*.json")
    data = json.loads(report.read_bytes())
    assert data["counts"]["done"] == data["counts"]["pending"] == 1
    assert data["items"] == json.loads(pick.progress.read_bytes())["items"]
    assert "Ctrl+C" in data["notes"][-1]["text"]


@pytest.mark.parametrize("answer,expected", [
    ("", "0123"), (" ALL ", "0123"), ("2", "1"), ("1-2", "012"),
    ("1，3", "023"), ("3", "3"), ("99", ""), (EOFError, "0123"),
], ids=["enter", "all", "single", "range", "list", "default", "out-of-range", "eof"])
def test_pick_preserves_existing_choices(pick, answer, expected):
    if answer is EOFError:
        pick.prompt.side_effect = EOFError
    else:
        pick.prompt.return_value = answer
    assert pick.run("--pick") == (0 if expected else 1)
    pick.prompt.assert_called_once()
    pick.session.close.assert_called_once()
    runner = pick.run.runner
    assert [c.args[0].uid for c in runner._process_leaf.call_args_list] == list(expected)
    assert runner._try_save_tree.call_count == len(expected)
    assert runner.report.notes == []
    if expected:
        state = json.loads(pick.progress.read_bytes())
        assert [row["uid"] for row in state["items"]] == list(expected)


def test_noninteractive_does_not_prompt(pick):
    assert pick.run("--units", "2") == 0
    pick.prompt.assert_not_called()
    pick.run.runner._process_leaf.assert_called_once_with(pick.leaves[1])
    pick.session.close.assert_called_once()


@pytest.mark.parametrize("after", [0, 1])
def test_directory_save_failure_stops_and_reports_pending(pick, monkeypatch, after):
    from upc import runstate

    saved = pick.progress.read_bytes()
    write = runstate.replace_bytes

    def deny(path, raw):
        nonlocal saved
        if Runner._process_leaf.call_count > after:
            raise PermissionError("synthetic-private")
        write(path, raw)
        saved = raw

    monkeypatch.setattr(runstate, "replace_bytes", deny)
    assert pick.run() == 1
    assert pick.progress.read_bytes() == saved
    assert Runner._process_leaf.call_count == after + 1
    pick.session.close.assert_called_once()
    report, = pick.output.glob("report_*.json")
    data = json.loads(report.read_bytes())
    assert data["counts"]["done"] == after + 1 and data["counts"]["pending"] == 3 - after
    assert "目录进度未保存" in data["notes"][-1]["text"]
    assert "目录进度未保存" in report.with_suffix(".md").read_text(encoding="utf-8")
    assert "synthetic-private" not in str(pick.log.method_calls)


def test_normal_stop_before_first_leaf_does_not_report_save_failure(pick, monkeypatch):
    before = pick.progress.read_bytes()
    monkeypatch.setattr(Runner, "_should_stop", Mock(return_value=True))
    assert pick.run() == 0
    pick.run.runner._try_save_tree.assert_not_called()
    assert pick.progress.read_bytes() == before and not pick.run.runner.report.notes
    pick.session.close.assert_called_once()


def test_retry_round_can_finish_and_persist(pick):
    def process(leaf):
        leaf.status = "failed" if Runner._process_leaf.call_count == 1 else "done"

    Runner._process_leaf.side_effect = process
    assert pick.run("--units", "2") == 0
    assert pick.run.runner._try_save_tree.call_count == 2
    item, = json.loads(pick.progress.read_bytes())["items"]
    assert item["status"] == "done" and not pick.run.runner.report.notes
    pick.session.close.assert_called_once()
