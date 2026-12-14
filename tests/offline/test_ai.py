"""Exercise real CLI decisions and JSON output without opening a browser."""
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from offline.contracts import require
from tools import study_ai as ai
from upc import mark_seen, progress, upload
from upc.runstate import RunState


def test_score_report_uses_real_written_json(flow):
    flow.quiz.side_effect = [{"voice": True, "score": 0.956},
                             {"voice": True, "score": 0}, {"score": 1}]
    assert flow.run() == 0
    report = json.loads(flow.report.read_text(encoding="utf-8"))
    assert report["voice_scores"] == [
        {"unit": "U", "name": "Item 0", "score": 95.6},
        {"unit": "U", "name": "Item 1", "score": 0.0},
    ]
    assert report["done"] == 3
    flow.session.close.assert_called_once()


@pytest.mark.parametrize("recover_at", [1, 2, None])
def test_empty_structure_recovery_is_bounded(flow, recover_at):
    results = [{}] * (recover_at or 3)
    if recover_at:
        results.append({"course": {"id": "synthetic"}})
    flow.session.page.evaluate.side_effect = results
    assert flow.run("--list") == (0 if recover_at else 1)
    assert flow.heal.call_count == (recover_at or 2)
    flow.quiz.assert_not_called()
    flow.session.close.assert_called_once()


@pytest.mark.parametrize("arg", ["--plan", "--leftover", "--list-micro", "--list"])
def test_query_preserves_progress(flow, arg):
    (flow.report.parent / "unknown_demo.json").write_text("{}", encoding="utf-8")
    RunState(flow.progress).mark("initial", "done")
    before = flow.progress.read_bytes()
    assert flow.run(arg) == 0
    flow.quiz.assert_not_called()
    if arg == "--leftover":
        assert (flow.report.parent / "leftover.md").is_file()
    require(flow.progress.read_bytes() == before, "query rewrote progress")


def test_missing_session_and_cancellation(flow, monkeypatch):
    flow.progress.with_name("api_session.json").unlink()
    wake = Mock()
    monkeypatch.setattr(ai, "_wake_wb", wake)
    monkeypatch.setattr(sys, "argv", ["study_ai.py", "--plan"])
    assert ai._run_cli() != 0
    flow.create.assert_not_called()
    monkeypatch.setattr(ai, "main", Mock(side_effect=KeyboardInterrupt))
    assert ai._run_cli() == 130
    wake.assert_not_called()


def test_consecutive_failure_recovery_precedes_alert(flow, monkeypatch):
    wake = Mock()
    monkeypatch.setitem(sys.modules, "wb_helper", SimpleNamespace(wake=wake))
    monkeypatch.setattr(ai, "_open_leaf", Mock(return_value=False))
    assert flow.run() == 0
    flow.heal.assert_called_once()
    wake.assert_not_called()
    flow.quiz.assert_not_called()
    report = json.loads(flow.report.read_text(encoding="utf-8"))
    assert [row["status"] for row in report["tasks"]] == ["open_failed"] * 3


def test_recovery_budget_is_bounded(flow, monkeypatch):
    wake = Mock()
    monkeypatch.setitem(sys.modules, "wb_helper", SimpleNamespace(wake=wake))
    monkeypatch.setattr(ai, "_open_leaf", Mock(return_value=False))
    flow.leaves[:] = [dict(flow.leaves[0], id=str(i)) for i in range(9)]
    assert flow.run() != 0
    assert flow.heal.call_count == 2
    assert ai._open_leaf.call_count == 9
    wake.assert_called_once()
    flow.quiz.assert_not_called()


def test_failed_recovery_aborts_and_closes(flow, monkeypatch):
    wake = Mock()
    monkeypatch.setitem(sys.modules, "wb_helper", SimpleNamespace(wake=wake))
    monkeypatch.setattr(ai, "_open_leaf", Mock(return_value=False))
    flow.heal.return_value = False
    assert flow.run() != 0
    flow.heal.assert_called_once()
    wake.assert_called_once()
    flow.session.close.assert_called_once()


def _retry_result(flow, monkeypatch, last):
    del flow.leaves[1:]
    checks = Mock(side_effect=[False, False, last])
    monkeypatch.setattr(progress, "micro_done", checks)
    monkeypatch.setattr(progress, "count_done", Mock(return_value=0))
    monkeypatch.setattr(progress, "verify", Mock(return_value=(0, 0)))
    assert flow.run("--verify") == 0
    assert checks.call_count == 3
    return RunState(flow.progress).retry_burned("m0")


@pytest.mark.parametrize("last", [False, True])
def test_retry_with_confirmed_outcome(flow, monkeypatch, last):
    assert _retry_result(flow, monkeypatch, last) is (not last)


def test_unknown_retry_must_not_be_cached(flow, monkeypatch):
    require(not _retry_result(flow, monkeypatch, None), "unknown result persisted")


def _check_dropdowns(separator):
    from upc.scoop import parse_scoops_from_html
    html = separator.join(
        f'<span class="fe-scoop" data-scoop-index="{n}">'
        '<i><p>点击选择</p></i><i><p>do</p></i><i><p>make</p></i></span>'
        for n in range(6)
    )
    actual = parse_scoops_from_html(html)
    expected = [{"index": str(n), "options": ["do", "make"]} for n in range(6)]
    if not separator and [item["index"] for item in actual] == ["0", "2", "4"]:
        require(actual == expected, "only three of six adjacent dropdowns found")
    assert actual == expected


def test_synthetic_dropdown_fixture():
    _check_dropdowns(" text ")


def test_adjacent_dropdowns():
    _check_dropdowns("")


def _submission(monkeypatch, mode, *, data=None, log=None, leaf_id="x"):
    page = Mock()
    button = Mock()
    page.query_selector.side_effect = lambda sel: (
        button if "data-upc-submit" in sel and mode != "missing" else None)

    def click(**kwargs):
        if mode == "timeout":
            raise TimeoutError("synthetic")
        if mode in ("rejected", "confirmed"):
            response = Mock(url="/newExploration/submit")
            response.json.return_value = {"code": 0 if mode == "confirmed" else 1}
            if data is not None:
                response.json.return_value["data"] = data
            page.on.call_args.args[1](response)

    def evaluate(code, *args):
        if code == ai.JS_SCAN:
            return {"questions": []}
        if code == ai.JS_FILL:
            return {"total": 1, "answered": 1}
        if code == ai.JS_FIND_SUBMIT:
            return {"hit": "提交"}
        if "ant-modal-confirm" in code and mode == "incomplete":
            return ["还有未作答"]
        return None

    button.click.side_effect = click
    page.evaluate.side_effect = evaluate
    monkeypatch.setattr(ai, "_transcripts", lambda: {leaf_id: {"text": "fixture"}})
    for name in ("_get_llm", "_handle_roleplay", "_pick_roleplay_role",
                 "_answer_open_questions", "_fill_selfcheck"):
        monkeypatch.setattr(ai, name, Mock(return_value=None))
    monkeypatch.setattr(upload, "fill_work_upload", Mock(return_value=True))
    result = ai._handle_quiz(Mock(), Mock(), log or Mock(), page, Mock(), Mock(), {"id": leaf_id})
    assert result["uploaded"] is True
    assert button.click.call_count == int(mode != "missing")
    page.on.assert_called_once()
    page.remove_listener.assert_called_once_with(*page.on.call_args.args)
    return result


@pytest.mark.parametrize("mode", ["missing", "timeout", "no_reply", "rejected"])
def test_requires_submission_evidence(monkeypatch, mode):
    result = _submission(monkeypatch, mode)
    require(not result.get("subjective_accepted"), "no success receipt")


def test_explicit_confirmation_and_incomplete_prompt(monkeypatch):
    assert _submission(monkeypatch, "confirmed")["subjective_accepted"] is True
    result = _submission(monkeypatch, "incomplete")
    assert result["incomplete"] is True
    assert not result.get("subjective_accepted")


@pytest.mark.parametrize("flag", ["bad", "uploading"])
def test_invalid_upload_not_ready(flag):
    page = Mock()
    page.evaluate.return_value = {"has": True, "items": 1, flag: True}
    result = upload.fill_work_upload(page, Mock(), {})
    page.set_input_files.assert_not_called()
    require(result is not True, "upload pending or failed")


def test_unknown_course_does_not_trust_cache():
    page = Mock(url="about:blank")
    page.evaluate.return_value = {"code": 0}
    result = mark_seen.mark_seen(page, Mock(), "x", hdr={"test": True},
                                 base={"courseId": "stale"})
    require(not result and not page.evaluate.called, "missing course must stop safely")


def test_unknown_upload_neither_done_nor_repeated(flow):
    del flow.leaves[1:]
    flow.quiz.return_value = {"submitted": "", "submission_status": "unknown"}
    assert flow.run("--passes", "2") == 0
    flow.quiz.assert_called_once()
    record = json.loads(flow.report.read_text(encoding="utf8"))
    assert record["tasks"][0]["status"] == "unknown"
    assert record["unconfirmed_count"] == 1
    entry = RunState(flow.progress).data["leaves"]["0"]
    assert entry["status"] == "unknown" and not entry.get("fails")


@pytest.mark.parametrize("mode", ["missing", "no_reply", "timeout", "rejected"])
def test_submission_result_is_explicit(mode, monkeypatch):
    result = _submission(monkeypatch, mode)
    assert not result["submitted"]
    assert result["submission_status"] == ("rejected" if mode == "rejected" else "unknown")


@pytest.mark.parametrize("option,method", [
    ("--reset-progress", "clear"),
    ("--retry-burn-reset", "reset_retry_burns"),
    ("--retry-manual", "reset_manual"),
    ("--retry-pc", "reset_pc_unsupported"),
])
def test_reset_failure_prevents_session_start(flow, monkeypatch, option, method):
    reset = Mock(return_value=False)
    monkeypatch.setattr(RunState, method, reset)
    assert flow.run(option) == 1
    reset.assert_called_once()
    flow.create.assert_not_called()
    assert not flow.report.exists()


@pytest.mark.parametrize("query", ["--plan", "--leftover", "--list", "--list-micro"])
def test_read_only_never_calls_mutators(query):
    args = ai._parse_args([query, "--reset-progress", "--retry-pc",
                           "--retry-manual", "--retry-burn-reset"])
    state = Mock(spec=RunState)
    assert ai._prepare_progress(args, state, Mock(), 7)
    assert not state.mock_calls


def test_zero_items_reset_is_successful(flow, monkeypatch):
    reset = Mock(return_value=0)
    monkeypatch.setattr(RunState, "reset_manual", reset)
    assert flow.run("--retry-manual") == 0
    reset.assert_called_once()
    flow.session.close.assert_called_once()


def test_voice_summary_without_name_keeps_null_in_json(flow):
    del flow.leaves[1:]
    flow.leaves[0]["name"] = None
    flow.quiz.return_value = {"voice": True, "score": 0}
    assert flow.run() == 0
    report = json.loads(flow.report.read_text(encoding="utf8"))
    assert report["voice_scores"] == [{"name": None, "unit": "U", "score": 0.0}]
    flow.session.close.assert_called_once()


@pytest.mark.parametrize("units,selected", [
    ("3-1，10", ["0", "1"]), ("1", ["0"]), ("01", []),
    ("[nit]", ["2"]), ("unIt 10", ["1"]), ("999", []),
])
def test_unit_selection_keeps_ai_title_rules(flow, units, selected):
    for leaf, name in zip(flow.leaves, ("Unit 1", "Unit 10", "U[nit] 3")):
        leaf["unit"] = name
    assert flow.run("--unit", units) == (0 if selected else 1)
    assert [c.args[6]["id"] for c in flow.quiz.call_args_list] == selected
