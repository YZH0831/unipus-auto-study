# -*- coding: utf-8 -*-
"""回归测试：口语题 SOE 评分在日志/报告里单独可见（离线）。

验证：
  1. _handle_quiz 拿到 score 时，口语题走专用日志格式（含「口语题评分」字样），
     客观题仍走旧的「判分 scorePct」格式；
  2. 报告汇总从 quiz.voice + quiz.score 提取口语分，转百分制；
     非口语题 / 无分数的条目被正确排除。

用法：python tests/test_voice_score_report.py
"""
import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from upc.study_results import build_report, score_message

SRC = (ROOT / "tools" / "study_ai.py").read_text(encoding="utf-8")
PASS, FAIL = 0, 0


def check(name, fn):
    global PASS, FAIL
    try:
        fn()
        PASS += 1
        print(f"  ✓ {name}")
    except Exception as exc:  # noqa: BLE001
        FAIL += 1
        print(f"  ✗ {name} — {type(exc).__name__}: {exc}")


def t_syntax():
    ast.parse(SRC)


def t_voice_score_log_branch():
    message = score_message(True, 0.956, [], 0)
    assert "口语题评分" in message and "SOE" in message
    assert "标准答案" not in message


def t_objective_still_old_format():
    assert score_message(False, 0.5, ["A"], 2) == "    判分：scorePct=0.5 标准答案=['A'] 分组=2 组"


def t_voice_score_report_field():
    report = build_report([], elapsed_seconds=0, done=0, unconfirmed_count=0, aborted=False)
    assert report["voice_scores"] == []


def t_behavior_extracts_only_voice():
    report = [
        {"name": "跟读A", "unit": "Unit1", "quiz": {"voice": True, "score": 0.956}},
        {"name": "选择B", "unit": "Unit1", "quiz": {"voice": False, "score": 0.5}},
        {"name": "口语C", "unit": "Unit2", "quiz": {"voice": True, "score": 0}},
        {"name": "口语D", "unit": "Unit2", "quiz": {"voice": True}},
        {"name": "无quiz", "quiz": None},
    ]
    got = build_report(report, elapsed_seconds=1, done=5, unconfirmed_count=0,
                       aborted=False)["voice_scores"]
    assert len(got) == 2, f"应只提取 2 题口语分，实际 {got}"
    assert got[0]["score"] == 95.6, f"首个分数换算错误: {got[0]}"
    assert got[1]["score"] == 0.0, f"0 分应保留而非丢弃: {got[1]}"


def t_behavior_log_format():
    assert "★ 口语题评分：96 分" in score_message(True, 0.956, [], 0)
    assert "★ 口语题评分：? 分" in score_message(True, None, [], 0)
    assert "判分：scorePct=0.5" in score_message(False, 0.5, [], 0)


def main():
    global PASS, FAIL
    PASS, FAIL = 0, 0
    print("[口语题评分可见性 · 回归测试]")
    check("源码语法正确", t_syntax)
    check("口语分数专用日志文案", t_voice_score_log_branch)
    check("客观题判分格式保留", t_objective_still_old_format)
    check("报告写入 voice_scores 字段", t_voice_score_report_field)
    check("行为：仅提取口语题且换算百分制", t_behavior_extracts_only_voice)
    check("行为：口语/客观日志格式分流", t_behavior_log_format)

    print("\n" + "=" * 60)
    print(f"结果：{PASS}/{PASS + FAIL} 通过" + (f"，{FAIL} 失败" if FAIL else "，全绿 ✓"))
    print("=" * 60)
    return 1 if FAIL else 0


class VoiceScoreRegression(unittest.TestCase):
    __test__ = False  # pytest collects the individual t_* functions

    def test_all_checks_passed(self):
        self.assertEqual(main(), 0)


if __name__ == "__main__":
    raise SystemExit(main())
