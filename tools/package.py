# -*- coding: utf-8 -*-
"""打包：白名单方式打 zip（避免把 .venv / 日志 / 密钥打进去）。

用法：python tools/package.py
产物：dist/unipus-auto-study-v<版本>.zip
"""
import argparse
import fnmatch
import os
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INCLUDE = [
    "main.py",
    "config.example.yaml",
    "requirements.txt",
    "VERSION",
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
    "setup.bat",
    "start.bat",
    "run.bat",
    "run_dry.bat",
    "SetDeepSeekKey.bat",
    "_gen_bat.py",
    "upc/*.py",
    "mobile/*.py",
    "mobile/README.md",
    "ui/index.html",
    "tools/*.py",
    "tests/*.py",
    "docs/*.md",
    "data/page_rules.yaml",
]

EXCLUDE = [
    "*.pyc", "__pycache__/*", ".venv/*", "logs/*", "output/*",
    "state/storage_state.json", "state/progress.json",
    "config.yaml", "data/answers.json", "dist/*",
]


def version():
    p = ROOT / "VERSION"
    return p.read_text(encoding="utf-8").strip() if p.exists() else "0.0.0"


def main():
    parser = argparse.ArgumentParser(description="按白名单构建分发包")
    parser.add_argument("--list", action="store_true", help="只列出归档路径")
    args = parser.parse_args()
    ver = version()
    out_dir = ROOT / "dist"
    out = out_dir / f"unipus-auto-study-v{ver}.zip"

    files = []
    for pattern in INCLUDE:
        for p in ROOT.glob(pattern):
            if not p.is_file() or p.is_symlink() or p.resolve() != p.absolute():
                continue
            rel = p.relative_to(ROOT).as_posix()
            if any(fnmatch.fnmatch(rel, ex) or fnmatch.fnmatch(p.name, ex)
                   for ex in EXCLUDE):
                continue
            files.append((p, rel))

    # 虚拟空占位不读取用户目录，也无需在源目录创建文件。
    files.extend((None, f"{name}/.gitkeep") for name in ("data", "state", "logs", "output"))
    files.sort(key=lambda item: item[1])
    required = {"main.py", "requirements.txt", "upc/__init__.py", "upc/atomic.py", "upc/study_results.py", "mobile/auto_twai.py",
                "mobile/talk.py", "mobile/mobile_uia.py", "mobile/adbenv.py", "mobile/device_cli.py", "ui/index.html",
                "config.example.yaml", "data/page_rules.yaml", "tools/ui_server.py",
                "setup.bat", "start.bat", "run.bat", "VERSION"}
    missing = required.difference(rel for _, rel in files)
    if missing:
        print(f"[ FAIL ] 分发包缺关键文件：{sorted(missing)}")
        return 2
    if args.list:
        for _, rel in files:
            print(rel)
        return 0

    out_dir.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out_dir, delete=False, suffix=".tmp") as f:
        tmp = Path(f.name)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for path, rel in files:
                member = f"unipus-auto-study/{rel}"
                if path is None:
                    zf.writestr(member, b"")
                else:
                    zf.write(path, member)
        with zipfile.ZipFile(tmp) as zf:
            if zf.testzip() or zf.namelist() != [f"unipus-auto-study/{r}" for _, r in files]:
                print("[ FAIL ] 分发包完整性校验失败")
                return 2
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)

    size = out.stat().st_size / 1024
    print(f"[ OK ] 打包完成：{out}")
    print(f"       共 {len(files)} 个文件，{size:.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
