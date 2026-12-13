"""单项执行结果与整遍报告。仅处理已采集的数据，不读取文件或访问外部服务。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, TypedDict


@dataclass(frozen=True)
class QuizOutcome:
    """每个任务独立判定。是否达到人工处理阈值由持久化计数决定。"""

    unsupported_pc: bool
    needs_upload: bool
    unknown: bool
    failed: bool
    accepted: bool
    skip_reason: str | None

    def result(self, *, manual: bool) -> tuple[dict[str, Any], str]:
        """返回报告字段与缓存状态。保留历史复合标记的两套优先级。"""
        fields: dict[str, Any] = {"status": "done"}
        if self.unsupported_pc:
            fields.update(status="unsupported_pc", unsupported_pc=True)
            if self.skip_reason:
                fields["skip_reason"] = self.skip_reason
        if self.needs_upload:
            fields.update(status="needs_upload", needs_upload=True)
        if self.accepted:
            fields.update(status="submitted_subjective", submitted_subjective=True)
        if manual:
            fields.update(status="needs_manual", needs_manual=True)
        elif self.failed:
            fields.update(status="incomplete", quiz_failed=True)
        if self.unknown:
            fields["status"] = "unknown"

        # 多个标记共存时，报告展示待评或待上传，缓存优先保存平台限制。
        status = str(fields["status"])
        if not (manual or self.unknown):
            if self.unsupported_pc:
                return fields, "unsupported_pc"
            if self.needs_upload:
                return fields, "needs_upload"
        return fields, status


def assess_quiz(
    quiz: Mapping[str, Any] | None, *, pass_index: int, bank_answered: bool
) -> QuizOutcome:
    """只判定本项。未知结果和主动跳过均不增加失败计数。"""
    q = quiz or {}
    pc = bool(q.get("unsupported_pc"))
    upload = bool(q.get("needs_upload"))
    unknown = q.get("submission_status") == "unknown"
    accepted = bool(q.get("subjective_accepted"))
    failed = False
    if not (pc or upload or unknown):
        seen = q.get("mark_seen") and (q.get("unrecognized") or q.get("submitted") == "标记已看")
        # 首遍未知答案的零分和已交卷待评的零分都不能单独判为失败。
        zero = q.get("score") == 0 and not accepted and (pass_index >= 1 or bank_answered)
        failed = bool(not seen and (
            q.get("unrecognized") or q.get("incomplete") or q.get("unanswered")
            or q.get("submitted") == "" or zero
        ))
    return QuizOutcome(pc, upload, unknown, failed, accepted and not failed, q.get("skip_reason"))


class VoiceScore(TypedDict):
    name: str | None
    unit: str | None
    score: float


class PassReport(TypedDict):
    elapsed_min: float
    done: int
    blue_gained: int
    unconfirmed_count: int
    aborted: bool
    micros_turned: list[str | None]
    unsupported_pc: list[str | None]
    needs_manual: list[str | None]
    incomplete: list[str | None]
    cached_skips: int
    manual_skips: int
    upload_skips: int
    submitted_subjective: list[str | None]
    submitted_subjective_skips: int
    voice_scores: list[VoiceScore]
    tasks: list[dict[str, Any]]


def build_report(
    tasks: list[dict[str, Any]], *, elapsed_seconds: float, done: int,
    unconfirmed_count: int, aborted: bool,
) -> PassReport:
    """汇总本遍记录。done 沿用实际处理量，可能与行数、成功数均不同。"""
    result: PassReport = {
        "elapsed_min": round(elapsed_seconds / 60, 1),
        "done": done, "blue_gained": 0,
        "unconfirmed_count": unconfirmed_count,
        "aborted": aborted,
        "micros_turned": [],
        "unsupported_pc": [],
        "needs_manual": [],
        "incomplete": [],
        "cached_skips": 0,
        "manual_skips": 0,
        "upload_skips": 0,
        "submitted_subjective": [],
        "submitted_subjective_skips": 0,
        "voice_scores": [],
        "tasks": tasks,
    }
    for row in tasks:
        result["blue_gained"] += row.get("blue_delta", 0)
        if row.get("micro_turned"):
            result["micros_turned"].append(row.get("micro"))
        name = row.get("name")
        match row.get("status"):
            case "unsupported_pc":
                result["unsupported_pc"].append(name)
            case "needs_manual":
                result["needs_manual"].append(name)
            case "incomplete":
                result["incomplete"].append(name)
            case "submitted_subjective":
                result["submitted_subjective"].append(name)
            case "skipped_cached_unsupported":
                result["cached_skips"] += 1
            case "skipped_needs_manual":
                result["manual_skips"] += 1
            case "needs_upload" | "skipped_needs_upload":
                result["upload_skips"] += 1
            case "skipped_submitted_subjective":
                result["submitted_subjective_skips"] += 1
        quiz = row.get("quiz") or {}
        score = quiz.get("score")
        if quiz.get("voice") and isinstance(score, (int, float)):
            result["voice_scores"].append({
                "name": name,
                "unit": row.get("unit"),
                "score": round(float(score) * 100, 1),
            })
    return result


def score_message(voice: bool, score: object, letters: object, groups: int) -> str:
    """保留评分来源、百分制显示和原有客观题日志格式。"""
    if voice:
        pct = f"{score * 100:.0f}" if isinstance(score, (int, float)) else "?"
        return f"    ★ 口语题评分：{pct} 分（SOE 语音评测，含准确度/流利度/完整度）"
    return f"    判分：scorePct={score} 标准答案={letters} 分组={groups} 组"
