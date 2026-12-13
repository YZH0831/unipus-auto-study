"""Import device scripts with fake dependencies on Windows and Linux."""
import importlib.util
import sys
from subprocess import TimeoutExpired
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from offline.contracts import require

SOURCE = Path(__file__).resolve().parents[2] / "mobile"


@pytest.fixture
def mobile(sandbox, monkeypatch):
    run = Mock(return_value=SimpleNamespace(stdout=b"", returncode=1))
    play = Mock()
    monkeypatch.setitem(sys.modules, "adbenv", SimpleNamespace(
        ADB="dummy", PY="dummy", FFMPEG="dummy", FFPROBE="dummy"))
    monkeypatch.setitem(sys.modules, "winsound",
                        SimpleNamespace(PlaySound=play, SND_FILENAME=0))

    def load(name):
        # mobile_uia creates shots/ at import time. Run an exact copy in tmp.
        source = SOURCE / (name + ".py")
        path = sandbox / ("fixture_" + source.name)
        path.write_bytes(source.read_bytes())
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        # Treat the copy as the module home but attribute executed lines to the
        # original file. Coverage must not look for sources in other sandboxes.
        code = compile(path.read_bytes(), str(source), "exec", dont_inherit=True)
        exec(code, module.__dict__)
        module.time = SimpleNamespace(sleep=Mock(), time=lambda: 100)
        module.subprocess = SimpleNamespace(run=run)
        return module

    load("device_cli")
    talk = load("talk")
    uia = load("mobile_uia")
    auto = load("auto_twai")
    talk.make_audio = Mock(return_value=("fixture", 1))
    auto.tap = Mock()
    return SimpleNamespace(auto=auto, talk=talk, uia=uia, run=run, play=play)


def test_bad_invocation_does_nothing(mobile, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["auto_twai.py"])
    assert mobile.auto.main() != 0
    mobile.auto.tap.assert_not_called()
    mobile.run.assert_not_called()


def test_unavailable_device(mobile, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["mobile_uia.py", "texts"])
    result = mobile.uia.main()
    assert mobile.run.called
    require(result != 0, "device command failed")


@pytest.mark.parametrize("state", ["unknown", "eval"])
def test_no_confirmation_is_not_success(mobile, monkeypatch, state):
    monkeypatch.setattr(sys, "argv", ["auto_twai.py", "--content", "synthetic"])
    mobile.auto.state = Mock(return_value=state)
    mobile.talk.dump_texts = Mock(return_value="")
    mobile.talk.send_seg = Mock(return_value=False)
    # Avoid keeping the production screenshot stream alive in a Mock call log.
    mobile.auto.subprocess.run = lambda *a, **kw: SimpleNamespace(stdout=b"", returncode=1)
    result = mobile.auto.main()
    mobile.talk.send_seg.assert_called_once()
    require(result != 0, "0 sent, 0 confirmed")


def test_retries_bounded(mobile):
    talk = mobile.talk
    talk.ensure_ready = Mock(return_value="recording")
    talk.detect = Mock(return_value="error")
    talk.tap = Mock()
    mobile.play.side_effect = [None, None, StopIteration("stop test safely")]
    try:
        ok = talk.send_seg("fixture", 1, 1)
    except StopIteration:
        assert mobile.play.call_count == 3
        require(False, "entered third attempt")
    assert not ok and mobile.play.call_count <= 2


def test_no_positive_evidence(mobile):
    talk = mobile.talk
    talk.ensure_ready = Mock(return_value="recording")
    talk.detect = Mock(side_effect=["preview", "unknown"])
    talk.tap = Mock()
    result = talk.send_seg("fixture", 1, 1)
    require(result is not True, "state unknown")


@pytest.mark.parametrize("confirmed", [False, True])
def test_mobile_finish_requires_final_confirmation(mobile, monkeypatch, confirmed):
    monkeypatch.setattr(sys, "argv", ["auto_twai.py", "--content", "fixture"])
    mobile.auto.state = Mock(return_value="eval")
    mobile.talk.dump_texts = Mock(return_value="已作答 (1/1)" if confirmed else "")
    mobile.talk.send_seg = Mock(return_value=True)
    assert (mobile.auto.main() == 0) is confirmed


def test_partial_failure_stops_before_submit(mobile, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["auto_twai.py", "--content", "fixture"])
    mobile.auto.state = Mock(return_value="eval")
    mobile.talk.dump_texts = Mock(return_value="已作答 (1/1)")
    mobile.talk.send_seg = Mock(return_value=False)
    result = mobile.auto.main()
    assert mobile.auto.BTN_SUBMIT not in [c.args[0] for c in mobile.auto.tap.call_args_list]
    assert result != 0


def test_standalone_mobile_failure_exit(mobile, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["talk.py", "fixture"])
    mobile.talk.send_seg = Mock(return_value=False)
    assert mobile.talk.main() != 0


@pytest.mark.parametrize("entry", ["auto", "talk", "uia"])
@pytest.mark.parametrize("cause,code", [
    (None, 7),
    (KeyboardInterrupt, 130),
    (PermissionError, 1),
    (TimeoutExpired, 1),
    (IndexError, 1),
    (ValueError, 1),
    (RuntimeError, None),
])
def test_mobile_cli_exit_contract(mobile, monkeypatch, capsys, entry, cause, code):
    module = getattr(mobile, entry)
    action = Mock(return_value=7)
    if cause:
        action.side_effect = cause("fixture", 1) if cause is TimeoutExpired else cause("fixture")
    monkeypatch.setattr(module, "_run", action)
    if code is None:
        with pytest.raises(RuntimeError, match="fixture"):
            module.main()
    else:
        assert module.main() == code
    action.assert_called_once_with()
    output = capsys.readouterr().out
    assert "fixture" not in output
    assert output == (f"设备任务失败 ({cause.__name__})\n" if code == 1 else "")
    mobile.run.assert_not_called()


def test_mobile_diagnostic_closes_file_on_timeout(mobile, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["auto_twai.py", "--content", "fixture"])
    mobile.auto.state = Mock(return_value="unknown")
    mobile.talk.send_seg = Mock(return_value=True)
    mobile.run.side_effect = TimeoutExpired("fixture", 1)
    assert mobile.auto.main() == 1
    assert mobile.run.call_args.kwargs["stdout"].closed
