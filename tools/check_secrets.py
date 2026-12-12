# -*- coding: utf-8 -*-
"""提交前密钥扫描：防止 api_key / 密码 / cookie 误传上公开仓库。

用法：python tools/check_secrets.py
退出码 0 表示未命中，1 表示疑似密钥，2 表示扫描不完整
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {".venv", ".git", "__pycache__", "logs", "output", "state",
             "dist", "node_modules", ".idea", ".vscode"}
SKIP_EXT = {".pyc", ".zip", ".png", ".jpg", ".jpeg", ".gif", ".ico",
            ".woff", ".woff2", ".ttf", ".wav", ".mp4", ".mp3"}

PATTERNS = [
    ("OpenAI/DeepSeek 密钥", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("通用 api_key 赋值", re.compile(
        r"""(?i)\b(?:api[_-]?key|access[_-]?token|secret[_-]?key|token)["']?\s*[:=]\s*"""
        r"""["']?([a-z0-9_.+/=-]{16,})(?=["'\s,;#]|$)""")),
    ("疑似密码", re.compile(
        r"""(?i)\b(?:password|passwd|pwd)["']?\s*[:=]\s*(?:(["'])([^'"\n]{6,})\1|([a-z0-9_!@#$%+-]{8,})(?=\s*(?:#|$)))""")),
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("Cookie 串", re.compile(r"""(?i)\b(?:set-)?cookie["']?\s*[:=]\s*["']?([^\s'"]{12,})""")),
    ("认证头", re.compile(r"""(?i)\b(?:proxy-)?authorization["']?\s*[:=]\s*["']?(?:bearer|basic)\s+([a-z0-9_./+=~-]{8,})""")),
]


def iter_files():
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.suffix.lower() in SKIP_EXT:
            continue
        if p.is_symlink() or not p.resolve().is_relative_to(ROOT.resolve()):
            continue
        yield p


def main():
    hits = []
    unreadable = []
    for path in iter_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            unreadable.append(path.relative_to(ROOT))
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for name, pat in PATTERNS:
                if pat.search(line):
                    hits.append((path.relative_to(ROOT), lineno, name))
                    break

    if unreadable:
        for rel in unreadable:
            print(f"[WARN] 无法扫描 {rel}")
        if not hits:
            return 2
    if not hits:
        print("[ OK ] 未命中当前敏感信息规则。")
        return 0

    print(f"[WARN] 发现 {len(hits)} 处疑似敏感信息：\n")
    for rel, lineno, name in hits:
        print(f"  {rel}:{lineno}  [{name}]")
    print()
    print("请确认这些是不是真密钥。是真的就删掉/改成占位再提交。")
    print("注意：config.yaml 已在 .gitignore 里，通常不会误传；")
    print("      但如果你改过 .gitignore，务必复查。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
