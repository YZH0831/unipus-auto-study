"""Shared CLI harness with a fake session and deterministic clock."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

@pytest.fixture
def flow(sandbox, monkeypatch):
    from tools import study_ai as ai
    from upc import browser, logutil, progress, voice

    state = sandbox / "state"
    state.mkdir()
    (state / "api_session.json").write_text("{}", encoding="utf-8")
    out = sandbox / "output"
    out.mkdir()
    log, session = Mock(), Mock()
    resource = {"resourceId": ai.BOOK_KEY["vls"], "instanceId": "fake"}
    course = {"courseResourceList": [resource], "classId": "fake"}
    session.context.request.get.return_value.json.return_value = {
        "value": {"courseList": [course]}}
    session.page.evaluate.return_value = {"course": {"id": "demo"}}
    session.page.query_selector.return_value = None
    create = Mock(return_value=session)
    leaves = [{"id": str(i), "unit": "U", "name": f"Item {i}", "micro_idx": i,
               "micro_id": f"m{i}", "path": str(i), "tab_type": "fixture"}
              for i in range(3)]
    heal = Mock(return_value=True)
    monkeypatch.setattr(browser, "BrowserSession", create)
    monkeypatch.setattr(logutil, "setup_logging", Mock(return_value=log))
    monkeypatch.setattr(voice, "install_init_patch", Mock(return_value=False))
    monkeypatch.setattr(progress, "scan", Mock(return_value=[]))
    monkeypatch.setattr(ai, "build_leaves", lambda tree: (leaves, []))
    monkeypatch.setattr(ai, "_relogin_and_reinject", heal)
    monkeypatch.setattr(ai, "time", SimpleNamespace(time=lambda: 100.0))
    for name in ("_clear_modals", "_dwell", "_play_media"):
        monkeypatch.setattr(ai, name, Mock(return_value=False))
    monkeypatch.setattr(ai, "_open_leaf", Mock(return_value=True))
    monkeypatch.setattr(ai, "_load_pass_map", Mock(return_value=set()))
    monkeypatch.setattr(ai, "_load_bank", Mock(return_value={}))
    quiz = Mock(return_value={"submitted": "ok"})
    monkeypatch.setattr(ai, "_handle_quiz", quiz)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["study_ai.py", "--passes", "1",
                                         "--no-verify", *args])
        return ai.main()

    return SimpleNamespace(session=session, create=create, heal=heal, run=run,
                           quiz=quiz, progress=state / "progress.json",
                           report=out / "study_ai_report.json", leaves=leaves)
