"""Offline preflight. Run in a disposable source checkout, without user data."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SAMPLE = "tests.test_offline::t_scoop_parse_real_page"
FOCUS = ("upc/study_results.py", "upc/runstate.py", "tools/study_ai.py",
         "tools/package.py", "tools/check_secrets.py", "mobile/auto_twai.py",
         "mobile/talk.py", "mobile/mobile_uia.py")
EXTRA = ("main.py", "upc/runner.py", "tools/study_ai.py", "tools/package.py",
         "upc/study_results.py", "mobile", "tests/offline/test_study_results.py",
         "tests/offline/test_ai.py", "tests/offline/test_distribution.py",
         "tests/offline/test_mobile.py", "tests/test_voice_score_report.py",
         "tests/test_manual_fixes.py", "maintenance", "tests/offline/test_quality.py")


def inventory() -> dict[str, str]:
    rows = (HERE / "contracts.tsv").read_text(encoding="utf-8").splitlines()
    expected = {}
    for row in rows:
        group, name = row.split("\t")
        if name in expected or not name or not group:
            raise ValueError("invalid contract inventory")
        expected[name] = group
    if not expected or SAMPLE not in expected:
        raise ValueError("missing contract inventory")
    return expected


def assess(xml: Path, expected: dict[str, str]) -> dict:
    """Reject silent deselection, duplicates, and unapproved skips even on exit 0."""
    results: dict[str, str] = {}
    duplicates = []
    for case in ElementTree.parse(xml).iter("testcase"):
        key = case.attrib["classname"] + "::" + case.attrib["name"]
        if key in results:
            duplicates.append(key)
        skip = case.find("skipped")
        if case.find("error") is not None:
            status = "error"
        elif case.find("failure") is not None:
            status = "failed"
        elif skip is None:
            status = "passed"
        elif skip.get("type") == "pytest.xfail":
            status = "xfail"
        elif (key == SAMPLE and skip.get("type") == "pytest.skip"
              and skip.get("message") == "缺少脱敏的历史样本，不读取用户 output"
              and not (ROOT / "tests/fixtures/scoop_sanitized.json").exists()):
            status = "sample_missing"
        else:
            status = "unexpected_skip"
        results[key] = status
    counts = Counter(results.values())
    missing = sorted(expected.keys() - results.keys())
    groups: dict[str, dict[str, int]] = {}
    for name, group in expected.items():
        if group != "-":
            entry = groups.setdefault(group, {"passed": 0, "total": 0})
            entry["total"] += 1
            entry["passed"] += int(results.get(name) == "passed")
    bad = {n: s for n, s in results.items() if s not in ("passed", "sample_missing")}
    return {"cases": len(results), "passed": counts["passed"],
            "failed": counts["failed"], "errors": counts["error"],
            "xfail": counts["xfail"], "sample_missing": counts["sample_missing"],
            "unexpected_skip": counts["unexpected_skip"], "issues": bad,
            "duplicates": duplicates, "missing": missing, "history": groups,
            "ok": bool(results) and not (missing or duplicates or bad)}


def distribution() -> list[str]:
    names = (HERE / "distribution.txt").read_text(encoding="utf-8").splitlines()
    if (not names or names != sorted(set(names))
            or len(set(n.casefold() for n in names)) != len(names)):
        raise ValueError("invalid distribution inventory")
    return names


def verify_archive(archive: Path, root: Path, names: list[str]) -> None:
    """Validate exact members before extraction. Do not trust paths from the ZIP."""
    with ZipFile(archive) as z:
        if z.namelist() != ["unipus-auto-study/" + n for n in names]:
            raise ValueError("archive inventory mismatch")
        for name, info in zip(names, z.infolist()):
            source = root / name
            if (name.startswith("/") or ":" in name or ".." in name.split("/")
                    or not source.resolve().is_relative_to(root.resolve())
                    or source.resolve() != source.absolute() or "\\" in name):
                raise ValueError("unsafe distribution path")
            expected = b"" if name in {f"{d}/.gitkeep" for d in ("state", "data", "logs", "output")} else source.read_bytes()
            if (info.external_attr >> 16) & 0o170000 == 0o120000 or info.file_size != len(expected) or z.read(info) != expected:
                raise ValueError("archive content mismatch")


def branches(report: Path) -> dict:
    data = json.loads(report.read_text(encoding="utf-8"))
    if not data["meta"]["branch_coverage"]:
        raise ValueError("branch data missing")
    summaries = {k.replace("\\", "/"): v["summary"] for k, v in data["files"].items()}
    selected = {"upc + tools + mobile": data["totals"]}
    selected.update({k: summaries[k] for k in FOCUS})
    return {k: [s["covered_branches"], s["num_branches"]] for k, s in selected.items()}


def run(out: Path) -> int:
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PYTEST_", "COVERAGE_", "PYTHONPATH", "PYTHONOPTIMIZE"))}
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", COVERAGE_FILE=str(out / ".coverage"),
               MYPY_CACHE_DIR=str(out / "mypy"))
    checks: dict[str, int] = {}
    summary: dict[str, Any] = {"python": sys.version.split()[0], "checks": checks}

    def step(name: str, *args: str, capture: bool = False) -> str:
        print("Checking", name, flush=True)
        proc = subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=ROOT,
                              env=env, stdout=subprocess.PIPE if capture else None,
                              encoding="utf-8", check=False)
        checks[name] = proc.returncode
        return proc.stdout or ""

    step("secrets", "tools/check_secrets.py")
    step("ruff", "-m", "ruff", "check", "--no-cache", ".")
    step("imports", "-m", "ruff", "check", "--no-cache", "--extend-select", "F401,F841", *EXTRA)
    step("types", "-m", "mypy")
    step("strict", "-m", "mypy", "--strict", "upc/study_results.py", "mobile/device_cli.py")
    listed = step("distribution", "tools/package.py", "--list", capture=True).splitlines()
    summary["distribution_items"] = len(listed)
    checks["inventory"] = int(listed != distribution())
    xml = out / "offline.xml"
    step("pytest", "-m", "coverage", "run", "--branch", "--source=upc,tools,mobile",
         "-m", "pytest", "-q", "--tb=short", "--junitxml=" + str(xml))
    cov = out / "coverage.json"
    step("coverage", "-m", "coverage", "json", "-o", str(cov))
    if xml.is_file():
        summary["tests"] = assess(xml, inventory())
    if not checks["coverage"] and cov.is_file():
        summary["branches"] = branches(cov)
    ok = not any(checks.values()) and summary.get("tests", {}).get("ok") and "branches" in summary
    summary["ok"] = bool(ok)
    (out / "quality.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--out", type=Path, help="new directory outside source tree")
    mode.add_argument("--archive", type=Path, help="verify an already built distribution")
    args = parser.parse_args()
    if args.archive:
        verify_archive(args.archive, ROOT, distribution())
        return 0
    if sys.flags.optimize:
        parser.error("optimized Python disables assertions")
    out = args.out or Path(tempfile.gettempdir()) / ("unipus-quality-" + uuid4().hex)
    out = out.resolve()
    if out.is_relative_to(ROOT):
        parser.error("write reports outside the source tree")
    out.mkdir(parents=True, exist_ok=False)
    print("Quality reports:", out, flush=True)
    return run(out)


if __name__ == "__main__":
    raise SystemExit(main())
