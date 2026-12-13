"""Controls for the checks that decide whether an offline run can pass."""
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
import yaml

from maintenance import quality


def report(tmp_path, names, status=None, reason=""):
    tree = ET.Element("testsuite")
    for key in names:
        module, name = key.split("::", 1)
        case = ET.SubElement(tree, "testcase", classname=module, name=name)
        if status:
            ET.SubElement(case, "skipped", type=status, message=reason)
    target = tmp_path / "offline.xml"
    ET.ElementTree(tree).write(target, encoding="utf-8")
    return target


def test_historical_inventory(sandbox):
    minimum = quality.inventory()
    result = quality.assess(report(sandbox, minimum), minimum)
    assert result["ok"]
    assert len(minimum) >= 284
    assert set(result["history"]) >= {f"F{i:02}" for i in range(1, 14)}
    assert sum(g["passed"] for g in result["history"].values()) >= 50


@pytest.mark.parametrize("kind", ["missing", "duplicate", "skip", "xfail", "wrong_reason"])
def test_green_process_cannot_mask_missing_contract(sandbox, kind):
    key = quality.SAMPLE if kind == "wrong_reason" else "demo::core"
    names = {"missing": [], "duplicate": [key, key]}.get(kind, [key])
    node = {"skip": "pytest.skip", "xfail": "pytest.xfail",
            "wrong_reason": "pytest.skip"}.get(kind)
    expected = {key: "F01"}
    assert not quality.assess(report(sandbox, names, node, "other"), expected)["ok"]


def test_only_absent_historical_sample_can_skip(sandbox, monkeypatch):
    monkeypatch.setattr(quality, "ROOT", sandbox)
    expected = {quality.SAMPLE: "-"}
    xml = report(sandbox, expected, "pytest.skip", "缺少脱敏的历史样本，不读取用户 output")
    assert quality.assess(xml, expected)["ok"]
    fixture = sandbox / "tests/fixtures/scoop_sanitized.json"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("{}", encoding="utf-8")
    assert not quality.assess(xml, expected)["ok"]


@pytest.mark.parametrize("fault", ["missing", "extra", "changed", "placeholder", "traversal"])
def test_archive_must_match_inventory_and_bytes(sandbox, fault):
    (sandbox / "main.py").write_bytes(b"known")
    target = sandbox / "package.zip"
    with ZipFile(target, "w") as output:
        if fault != "missing":
            output.writestr("unipus-auto-study/main.py", b"other" if fault == "changed" else b"known")
        output.writestr("unipus-auto-study/state/.gitkeep", b"x" if fault == "placeholder" else b"")
        if fault in ("extra", "traversal"):
            output.writestr("unipus-auto-study/" + ("config.yaml" if fault == "extra" else "../file"), b"")
    with pytest.raises(ValueError):
        quality.verify_archive(target, sandbox, ["main.py", "state/.gitkeep"])


def test_release_waits_for_tested_commit_and_archive():
    workflows = Path(__file__).resolve().parents[2] / ".github/workflows"

    def jobs(name):
        return yaml.safe_load((workflows / name).read_text(encoding="utf-8"))["jobs"]

    ci = jobs("offline-tests.yml")["offline"]
    assert any("maintenance/quality.py --out" in step.get("run", "") and
               not step.get("continue-on-error") for step in ci["steps"])
    assert "inputs.sha" in ci["steps"][0]["with"]["ref"]
    release = jobs("release.yml")
    assert release["offline"]["uses"] == "./.github/workflows/offline-tests.yml"
    assert "needs.resolve.outputs.sha" in release["offline"]["with"]["sha"]
    publish = release["release"]
    assert {"resolve", "offline"} <= set(publish["needs"])
    assert "needs.resolve.outputs.sha" in publish["env"]["TESTED_SHA"]
    script = "\n".join(step.get("run", "") for step in publish["steps"])
    assert (script.index("git rev-parse HEAD") < script.index("python tools/package.py")
            < script.index("maintenance/quality.py --archive") < script.index("gh release create"))
