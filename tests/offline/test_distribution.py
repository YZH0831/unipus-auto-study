"""Build and inspect real ZIP files exclusively from allowlisted test inputs."""
import json
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from maintenance.quality import distribution, verify_archive
from offline.contracts import require
from tools import check_secrets, package, ui_server
from upc import logutil, page_rules

SOURCE = Path(__file__).resolve().parents[2]
PRIVATE = (
    "config.yaml", "config.yaml.webbak", "config.yaml.bak", "config.yaml.bak-1",
    "state/api_session.json", "state/storage_state.json", "state/progress.json",
    "state/ui_profile/Cookies", "output/fixture.json", "logs/debug.log",
    "data/answers.json", "data/answer_bank.json", "data/transcripts.json",
    "data/answer_bank.json.lock", "data/.write-synthetic.tmp",
    "data/audio_index.json", "data/question_pool.json", "data/audio_cache/sample.wav",
    "mobile/shots/screen.png", ".venv/private.py",
)
CANARY = b"DISPOSABLE_PRIVATE_CONTENT_912"


@pytest.fixture
def staging(sandbox, monkeypatch):
    root = sandbox / "staging"
    names = [
        "main.py", "config.example.yaml", "requirements.txt", "VERSION",
        "README.md", "CHANGELOG.md", "setup.bat", "start.bat", "run.bat",
        "run_dry.bat", "SetDeepSeekKey.bat", "_gen_bat.py", "mobile/README.md",
        "ui/index.html", "data/page_rules.yaml"
    ]
    for folder in ("tools", "mobile", "upc", "tests"):
        names.extend(p.relative_to(SOURCE).as_posix() for p in (SOURCE / folder).glob("*.py"))
    for name in names:
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes((SOURCE / name).read_bytes())
    for name in PRIVATE:
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(CANARY)
    monkeypatch.setattr(package, "ROOT", root)
    monkeypatch.setattr(sys, "argv", ["package.py"])
    return root


def _build(root):
    assert package.main() == 0
    archive, = (root / "dist").glob("*.zip")
    verify_archive(archive, root, distribution())
    with ZipFile(archive) as obj:
        assert obj.testzip() is None
        names = obj.namelist()
        assert len(names) == len(set(names))
        assert all(n.startswith("unipus-auto-study/") and ".." not in Path(n).parts
                   for n in names)
        return {n.split("/", 1)[1]: obj.read(n) for n in names}


def test_release_contents_and_privacy(staging):
    contents = _build(staging)
    for name in ("main.py", "upc/__init__.py", "upc/config.py", "tools/ui_server.py",
                 "ui/index.html", "config.example.yaml", "mobile/auto_twai.py",
                 "mobile/talk.py", "mobile/mobile_uia.py", "mobile/adbenv.py",
                 "mobile/device_cli.py", "upc/study_results.py",
                 "setup.bat", "start.bat", "run.bat", "requirements.txt", "VERSION"):
        assert contents[name] == (staging / name).read_bytes()
    assert not set(contents).intersection(PRIVATE)
    assert not any(CANARY in value for value in contents.values())


def test_rules_roundtrip_in_release(staging, monkeypatch):
    contents = _build(staging)
    key = "data/page_rules.yaml"
    target = staging / "extracted" / key
    target.parent.mkdir(parents=True)
    if key in contents:
        target.write_bytes(contents[key])
    monkeypatch.setattr(page_rules, "RULES_FILE", target)
    monkeypatch.setattr(ui_server, "RULES_FILE", target)
    assert page_rules.load(force=True)["resume"]["enabled"] is True
    result = ui_server.update_rules({"ttl_days": 4})
    require(key in contents, "missing rule file prevents panel edits")
    assert contents[key] == (staging / key).read_bytes()
    assert result["ok"] and page_rules.load(force=True)["resume"]["ttl_days"] == 4


def test_package_list_preserves_files(staging, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["package.py", "--list"])
    dist = staging / "dist"
    dist.mkdir()
    existing = dist / f"unipus-auto-study-v{package.version()}.zip"
    existing.write_bytes(b"previous-build")
    before = set(staging.rglob("*"))
    assert package.main() == 0
    require(existing.read_bytes() == b"previous-build" and set(staging.rglob("*")) == before,
            "list wrote to disk")


def _scan(sandbox, monkeypatch, name, content):
    root = sandbox / "scanner"
    root.mkdir()
    (root / name).write_text(content, encoding="utf-8")
    monkeypatch.setattr(check_secrets, "ROOT", root)
    return check_secrets.main()


def test_secret_scanner_no_false_positive(sandbox, monkeypatch):
    assert _scan(sandbox, monkeypatch, "safe.txt", "api_key: ''") == 0


@pytest.mark.parametrize("kind", ["quoted", "cookie"])
def test_secret_scanner_positive_controls(sandbox, monkeypatch, kind):
    value = "SYNTHETIC" * 6
    key = "api_key" if kind == "quoted" else "Cookie"
    assert _scan(sandbox, monkeypatch, "fixture.txt", f'{key}: "{value}"') == 1


@pytest.mark.parametrize("kind", ["yaml", "authorization", "comment", "mixed", "template"])
def test_secret_scanner_does_not_miss_values(sandbox, monkeypatch, kind):
    fake = "SYNTHETIC" * 3
    lines = {"yaml": f"api_key: {fake}", "authorization": f"Authorization: Bearer {fake}",
             "comment": '# ' + 'password' + ' = ' + json.dumps(fake), "mixed": f'api_key = "{fake}" # example',
             "template": f'api_key: "{fake}"'}
    filename = "config.example.yaml" if kind == "template" else "sample.yaml"
    rc = _scan(sandbox, monkeypatch, filename, lines[kind])
    require(rc == 1, f"{kind} sample missed")


def test_scanner_does_not_repeat_value(sandbox, monkeypatch, capsys):
    fake = "SYNTHETIC" * 3
    assert _scan(sandbox, monkeypatch, "synthetic", f'api_key = "{fake}"') == 1
    output = capsys.readouterr()
    require(fake not in output.out + output.err, "scanner printed fake value")


@pytest.mark.parametrize("formatter,prefix", [
    (logutil.mask, "Authorization: Bearer "), (ui_server._safe_line, "Authorization: Bearer "),
    (logutil.mask, 'password="'), (logutil.mask, "Cookie: sid="),
])
def test_log_privacy(formatter, prefix):
    value = "FAKE_SAMPLE_012345678"
    require(value not in formatter(prefix + value), "unmasked sample")


def test_list_matches_real_package(staging, capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["package.py", "--list"])
    assert package.main() == 0
    assert not (staging / "dist").exists()
    listed = capsys.readouterr().out.splitlines()
    monkeypatch.setattr(sys, "argv", ["package.py"])
    assert listed == sorted(_build(staging))


def test_missing_rules_preserves_previous_package(staging):
    _build(staging)
    previous, = (staging / "dist").glob("*.zip")
    before = previous.read_bytes()
    (staging / "data/page_rules.yaml").unlink()
    assert package.main() != 0
    assert previous.read_bytes() == before


@pytest.mark.parametrize("formatter", [logutil.mask, ui_server._safe_line])
def test_quoted_and_multi_cookie_secrets(formatter):
    value = "temporary" * 3
    for line in ['"password": "' + value + ' with space"', "Set-Cookie: one=a; two=" + value,
                 "Authorization: Basic " + value]:
        assert value not in formatter(line)


def test_variable_reference_is_not_plaintext(sandbox, monkeypatch):
    line = 'password = cfg_pass or load_secret("account_password")'
    assert _scan(sandbox, monkeypatch, "sample.py", line) == 0
