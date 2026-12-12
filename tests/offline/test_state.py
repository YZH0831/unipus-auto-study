"""Persistence, alternate configuration, runner and report contracts."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from offline.contracts import require
from tools import api_run
from upc import config, page_rules, runner
from upc.report import Report
from upc.runstate import RunState


@pytest.fixture
def cfg(sandbox):
    path = sandbox / "config.yaml"
    path.write_text("{}", encoding="utf-8")
    return config.load_config(path)


def _runner(cfg):
    r = runner.Runner(cfg, Mock(), SimpleNamespace())
    r.report.course = "fictional"
    r.report.leaves = [runner.M.Leaf("x", "fixture")]
    return r


def test_tree_save_preserves_ai_progress(cfg):
    path = Path(cfg.state_dir) / "progress.json"
    state = RunState(path)
    state.mark("x", "submitted_subjective")
    state.burn_retry("m")
    assert state.cached_status("x") == "submitted_subjective"
    _runner(cfg)._try_save_tree()
    after = RunState(path)
    require(after.cached_status("x") == "submitted_subjective" and after.retry_burned("m"),
            "cache disappeared after directory save")


def test_ai_save_preserves_existing_directory(cfg):
    path = Path(cfg.state_dir) / "progress.json"
    path.parent.mkdir()
    tree = {"course": "sample", "items": [{"uid": "x", "status": "done"}]}
    path.write_text(json.dumps(tree), encoding="utf-8")
    RunState(path).mark("other", "needs_manual")
    after = json.loads(path.read_text(encoding="utf-8"))
    require(after.get("items") == tree["items"] and after.get("course") == "sample",
            "legacy directory lost")


def _profile(user):
    return "account:\n  username: " + user + "\n  password: synthetic-value\n"


def test_other_profile_never_changes_default(cfg, sandbox, monkeypatch):
    default, selected = sandbox / "config.yaml", sandbox / "alternate.yaml"
    default.write_text(_profile("original"), encoding="utf-8")
    selected.write_text(_profile("other"), encoding="utf-8")
    before = default.read_bytes()
    monkeypatch.setattr(api_run, "ROOT", sandbox)
    monkeypatch.setattr(api_run, "save_secret", Mock(return_value=True))
    monkeypatch.setattr(api_run, "load_secret", Mock(return_value=""))
    user, _ = api_run.load_account(config.load_config(selected))
    assert user == "other"
    require(default.read_bytes() == before, "unselected configuration was modified")


@pytest.mark.parametrize("fail_at", [1, 2])
def test_partial_store_failure_preserves_original(sandbox, monkeypatch, fail_at):
    path = sandbox / "config.yaml"
    path.write_text(_profile("local"), encoding="utf-8")
    before = path.read_bytes()
    fake = Mock(side_effect=[True] * (fail_at - 1) + [False])
    monkeypatch.setattr(api_run, "save_secret", fake)
    assert not api_run.save_credentials(sandbox, "local", "dummy")
    assert fake.call_count == fail_at
    assert path.read_bytes() == before


def test_strict_config_and_diagnostic_fallback(sandbox):
    path = sandbox / "alt.yaml"
    assert config.load_config(path, strict=False).browser.mode == "launch"
    with pytest.raises(SystemExit):
        config.load_config(path)
    path.write_text("quiz:\n  strategy: nonexistent\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="strategy"):
        config.load_config(path)


def test_single_page_is_processed_once(cfg, monkeypatch):
    r = _runner(cfg)
    leaf = r.report.leaves[0]
    r.session, r.popup, r.humanizer = Mock(), Mock(), Mock()
    r._bootstrap = Mock()
    r._enter_course = Mock(return_value=True)
    r._scan = Mock(return_value=[leaf])
    r._select = lambda leaves: leaves
    r._should_stop = lambda: False
    r._plan_budget = Mock()
    r._risk_detected = lambda page: False
    cfg.quiz.enabled = False
    cfg.safety.min_task_interval_s = 0
    r.budget.next_seconds = Mock(return_value=0)
    monkeypatch.setattr(runner.M, "click_leaf", Mock(return_value=True))
    monkeypatch.setattr(runner.T, "list_tabs", Mock(return_value=[]))
    monkeypatch.setattr(runner.V, "find_media", Mock(return_value=(None, None)))
    rc = r.run()
    r.session.close.assert_called_once()
    if "positional arguments" in leaf.note and "_process_task" in leaf.note:
        require(leaf.status == "done", leaf.note)
    assert rc == 0 and leaf.status == "done"
    assert r.report.to_dict()["counts"]["failed"] == 0
    r.budget.next_seconds.assert_called_once()


def test_report_roundtrip(cfg):
    r = _runner(cfg)
    r.report.leaves[0].status = "failed"
    md = r.report.save()
    data = json.loads(md.with_suffix(".json").read_text(encoding="utf8"))
    assert data["counts"]["failed"] == 1
    assert "失败" in md.read_text(encoding="utf8")


@pytest.mark.parametrize("failure", ["md", "json", "both"])
def test_partial_report_must_not_claim_full_success(cfg, failure, monkeypatch):
    log = Mock()
    write_text = Path.write_text

    def selective_write(path, *args, **kwargs):
        if failure == "both" or path.suffix == "." + failure:
            raise OSError("injected storage error")
        return write_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", selective_write)
    result = Report(cfg, log).save()
    assert log.warning.call_count >= 1
    actual = sorted(p.suffix for p in Path(cfg.output_dir).iterdir())
    assert actual == {"both": [], "md": [".json"], "json": [".md"]}[failure]
    require("报告已生成" not in str(log.info.call_args_list)
            and (result is None or result.exists()), "false success or nonexistent path")


def test_independent_writers_keep_both(sandbox):
    path = sandbox / "progress.json"
    a, b = RunState(path), RunState(path)
    a.mark("first", "needs_manual")
    assert RunState(path).cached_status("first") == "needs_manual"
    b.mark("second", "submitted_subjective")
    view = RunState(path)
    assert view.cached_status("second") == "submitted_subjective"
    require(view.cached_status("first") == "needs_manual", "lost first record")


def test_disabled_resume_keeps_disk_untouched(sandbox):
    path = sandbox / "disabled.json"
    state = RunState(path, enabled=False)
    state.mark("x", "done")
    assert not path.exists()
    state.count_fail("x")
    require(not path.exists(), "disabled store created a file")


def test_replace_failure_preserves_last_complete_file(sandbox, monkeypatch):
    path = sandbox / "progress.json"
    state = RunState(path)
    state.mark("before", "done")
    before = path.read_bytes()
    replace = Mock(side_effect=PermissionError("simulated lock"))
    monkeypatch.setattr("os.replace", replace)
    state.mark("after", "needs_manual")
    replace.assert_called_once()
    assert path.read_bytes() == before


def test_failed_replace_is_visible(sandbox, monkeypatch):
    log = Mock()
    state = RunState(sandbox / "progress.json", log=log)
    monkeypatch.setattr("os.replace", Mock(side_effect=OSError("full")))
    result = state.mark("id", "needs_manual")
    require(result is False or log.warning.called or log.error.called,
            "no failure result or warning")


@pytest.mark.parametrize("value", ["resume: null", "navigation: []"])
def test_malformed_rule_section_falls_back(sandbox, monkeypatch, value):
    path = sandbox / "bad.yaml"
    path.write_text(value, encoding="utf-8")
    monkeypatch.setattr(page_rules, "RULES_FILE", path)
    try:
        rules = page_rules.load(force=True)
    except AttributeError as exc:
        if "has no attribute 'get'" not in str(exc):
            raise
        require(False, str(exc))
    assert rules["navigation"]["goto_retries"] == 2
    assert rules["resume"]["ttl_days"] == 7


def test_string_false_does_not_enable_resume(sandbox, monkeypatch):
    path = sandbox / "rule.yaml"
    path.write_text('resume:\n  enabled: "false"\n', encoding="utf-8")
    monkeypatch.setattr(page_rules, "RULES_FILE", path)
    require(page_rules.load(force=True)["resume"]["enabled"] is False, "false enabled")


def test_cache_expiry_with_fixed_clock(sandbox, monkeypatch):
    now = SimpleNamespace(time=lambda: 1000)
    monkeypatch.setattr("upc.runstate.time", now)
    state = RunState(sandbox / "ttl.json", ttl_days=1)
    state.mark("x", "needs_manual")
    state.burn_retry("m")
    now.time = lambda: 1000 + 86400 - 1
    assert state.cached_status("x") and state.retry_burned("m")
    now.time = lambda: 1000 + 86400
    assert not state.cached_status("x") and not state.retry_burned("m")


def test_clear_keeps_directory_and_unknown_fields(sandbox):
    p = sandbox / "progress.json"
    original = {"course": "sample", "items": [1], "future": {"x": 1}}
    p.write_text(json.dumps(original), encoding="utf8")
    a = RunState(p)
    a.mark("x", "needs_manual")
    a.burn_retry("a")
    a.clear()
    after = json.loads(p.read_text(encoding="utf8"))
    assert original.items() <= after.items()
    assert not after["leaves"] and not after.get("micros")


def test_corrupt_snapshot_survives_write_attempt(sandbox):
    p = sandbox / "progress.json"
    p.write_bytes(b"{broken")
    log = Mock()
    assert RunState(p, log=log).mark("x", "done") is False
    assert p.read_bytes() == b"{broken" and log.warning.called


def test_concurrent_writers_increment_same_key(sandbox):
    from concurrent.futures import ThreadPoolExecutor
    p = sandbox / "progress.json"
    writers = [RunState(p) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(pool.map(lambda state: state.count_fail("x"), writers))
    assert sorted(values) == [1, 2, 3, 4]
    assert RunState(p).data["leaves"]["x"]["fails"] == 4


def test_custom_profile_does_not_use_default_vault(sandbox, monkeypatch):
    p = sandbox / "selected.yaml"
    p.write_text(_profile("different"), encoding="utf8")
    store = Mock()
    monkeypatch.setattr(api_run, "save_secret", store)
    monkeypatch.setattr(api_run, "load_secret", store)
    cfg = config.load_config(p)
    assert api_run.load_account(cfg) == ("different", "synthetic-value")
    assert "_source_path" not in cfg
    assert p.read_text(encoding="utf8") == _profile("different")
    store.assert_not_called()


def test_query_ignores_reset_and_confirmed_dumps(flow):
    (flow.report.parent / "incomplete_demo.json").write_text("{}", encoding="utf8")
    RunState(flow.progress).mark("initial", "needs_manual")
    before = flow.progress.read_bytes()
    assert flow.run("--plan", "--reset-progress") == 0
    assert flow.progress.read_bytes() == before
    assert flow.run("--list") == 0
    assert flow.progress.read_bytes() == before


def test_failed_write_does_not_claim_cache(sandbox, monkeypatch):
    state = RunState(sandbox / "progress.json")
    monkeypatch.setattr("os.replace", Mock(side_effect=PermissionError("busy")))
    assert state.mark("x", "needs_manual") is False
    assert not state.cached_status("x")
    assert not list(sandbox.glob("*.tmp"))


def test_ciphertext_replacement_failure_preserves_old(sandbox, monkeypatch):
    from upc import secret
    monkeypatch.setattr(secret, "_protect", lambda raw: b"opaque" + raw)
    assert secret.save_secret("sample", "old")
    p = secret._path("sample")
    original = p.read_bytes()
    monkeypatch.setattr("os.replace", Mock(side_effect=PermissionError("busy")))
    assert not secret.save_secret("sample", "new")
    assert p.read_bytes() == original
    assert not list(p.parent.glob("*.tmp"))


def test_failed_session_replace_keeps_previous(cfg, monkeypatch):
    api = api_run.UnipusAPI(cfg, Mock())
    try:
        assert api.save_session()
        before = api._sess_file.read_bytes()
        api.school_id = "alternate"
        monkeypatch.setattr("os.replace", Mock(side_effect=PermissionError("busy")))
        assert not api.save_session()
        assert api._sess_file.read_bytes() == before
    finally:
        api.session.close()


def test_selected_config_session_separated(cfg, sandbox, monkeypatch):
    monkeypatch.setattr(api_run, "ROOT", sandbox)
    custom = sandbox / "alt.yaml"
    custom.write_text(_profile("alternate"), encoding="utf8")
    selected = config.load_config(custom)
    api_run.load_account(selected)
    api = api_run.UnipusAPI(selected, Mock())
    try:
        assert api._sess_file != Path(cfg.state_dir) / "api_session.json"
    finally:
        api.session.close()


def test_invalid_config_blocks_real_run_but_not_diagnostics(flow, sandbox):
    path = sandbox / "config.yaml"
    path.write_text("browser:\n  mode: invalid\n", encoding="utf8")
    assert config.load_config(path, strict=False).browser.mode == "invalid"
    with pytest.raises(SystemExit, match="browser.mode"):
        flow.run()
    flow.create.assert_not_called()


@pytest.mark.parametrize("text", ["[]", "account: null", "duration: []", "quiz: [broken"])
def test_invalid_config_structure_reports_safe_message(sandbox, text):
    file = sandbox / "config.yaml"
    file.write_text(text, encoding="utf8")
    with pytest.raises(SystemExit, match="配置错误") as error:
        config.load_config(file)
    assert text not in str(error.value)


def test_no_repeat_when_accepted_result_cannot_be_saved(flow, monkeypatch):
    del flow.leaves[1:]
    flow.quiz.return_value = {"subjective_accepted": True, "score": 0}
    monkeypatch.setattr(RunState, "mark", Mock(return_value=False))
    assert flow.run("--passes", "2") != 0
    flow.quiz.assert_called_once()
    data = json.loads(flow.report.read_text(encoding="utf8"))
    assert data["tasks"][0]["persistence_failed"] is True
    assert data["aborted"] is True


def test_report_failure_does_not_overwrite_previous(flow, monkeypatch):
    from tools import study_ai
    flow.report.write_bytes(b"previous")
    monkeypatch.setattr(study_ai, "replace_bytes", Mock(side_effect=OSError("full")))
    assert flow.run() != 0
    assert flow.report.read_bytes() == b"previous"
    flow.session.close.assert_called_once()


def test_default_session_save_failure_exits_and_closes(sandbox, monkeypatch):
    import sys
    path = sandbox / "config.yaml"
    path.write_text(_profile("fixture"), encoding="utf8")
    monkeypatch.setattr(api_run, "ROOT", sandbox)
    monkeypatch.setattr(api_run, "load_account", Mock())
    monkeypatch.setattr(api_run, "setup_logging", Mock())
    api = Mock(school_id="")
    api.save_session.return_value = False
    monkeypatch.setattr(api_run, "UnipusAPI", Mock(return_value=api))
    monkeypatch.setattr(sys, "argv", ["api_run.py", "--session-only", "--no-cache"])
    assert api_run.main() == 1
    api.session.close.assert_called_once()
