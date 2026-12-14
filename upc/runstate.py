# -*- coding: utf-8 -*-
"""本地断点续跑快照（state/progress.json，已在 .gitignore 里）。

目录快照与断点缓存共用同一文件。更新前加锁并重读，保留其他入口的字段。
写盘用 tmp + os.replace 原子替换，Ctrl+C / 崩溃都不会留下半截 JSON。
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial, wraps
import json
import os
import re
import time
from pathlib import Path

from .atomic import locked_file as _locked, replace_bytes


@dataclass(frozen=True)
class FailureUpdate:
    """本次更新的结果。禁用续跑时仅代表本轮内存状态。"""

    count: int
    manual: bool


def _failure_count(record: dict) -> int:
    """兼容旧版十进制字符串，拒绝截断或覆盖损坏的计数。"""
    prior = record.get("fails", 0)
    if isinstance(prior, str) and prior.strip().isdecimal():
        prior = int(prior)
    if type(prior) is not int or prior < 0:
        raise ValueError("invalid failure count")
    return prior


def _history_keys(dump_dir) -> list[str]:
    try:
        entries = os.scandir(dump_dir)
    except FileNotFoundError:
        return []
    pattern = re.compile(r"incomplete_(.+)\.json")
    keys = []
    with entries as iterator:
        for entry in iterator:
            match = pattern.fullmatch(entry.name)
            if match and entry.is_file(follow_symlinks=False):
                keys.append(match.group(1))
    return keys


def _update(method, *, in_memory=False):
    @wraps(method)
    def update(self, *args, **kwargs):
        if not self.enabled:
            # 停用磁盘缓存仍要保留本轮的失败上限。
            return method(self, *args, **kwargs) if in_memory else 0
        previous = self.data
        try:
            with _locked(self.path):
                self.data = self._read()
                return method(self, *args, **kwargs)
        except (OSError, ValueError, KeyboardInterrupt) as exc:
            # 中断可能发生在原子替换前或后，磁盘上的完整版本才是最终结果。
            try:
                self.data = self._read()
            except (OSError, ValueError):
                self.data = previous
            if isinstance(exc, KeyboardInterrupt):
                raise
            if self.log:
                self.log.warning(f"进度更新失败 ({type(exc).__name__})")
            return False
    return update


class RunState:
    # 本地判定「程序无需再做」的叶子（重做纯浪费时长，直接跳过）：
    #   unsupported_pc        = 平台要求 App 端完成
    #   needs_upload          = 需手动上传作品文件
    #   needs_manual          = 同一页面反复失败（题型暂不支持），需手动完成
    #   submitted_subjective  = 作品/录音题已交卷（平台不即时判分，等老师评分）
    SKIP_STATUSES = ("unsupported_pc", "needs_upload", "needs_manual",
                     "submitted_subjective")

    def __init__(self, path, ttl_days: float = 7.0, enabled: bool = True,
                 log=None):
        self.path = Path(path)
        self.ttl = float(ttl_days) * 86400
        self.enabled = bool(enabled)
        self.log = log
        self.data = {"version": 1, "updated_at": 0, "leaves": {}}
        if self.enabled:
            try:
                self.data = self._read()
            except (ValueError, OSError) as exc:
                if self.log:
                    self.log.warning(f"无法读取进度，保留原文件 ({type(exc).__name__})")

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        if (not isinstance(data, dict) or not isinstance(data.get("leaves", {}), dict)
                or not isinstance(data.get("micros", {}), dict)):
            raise ValueError("invalid progress structure")
        data.setdefault("version", 1)
        data.setdefault("updated_at", 0)
        data.setdefault("leaves", {})
        return data

    def _save(self):
        if not self.enabled:
            return
        replace_bytes(self.path, json.dumps(self.data, ensure_ascii=False, indent=2).encode("utf-8"))

    @_update
    def save_tree(self, course, items):
        self.data.update(course=course, items=items)
        self._save()

    def cached_status(self, leaf_id) -> str:
        """返回有效期内缓存的跳过状态（''=没缓存）。

        只认 SKIP_STATUSES 里「程序无需再做」的结论：unsupported_pc（平台要求
        App 端）/ needs_upload（需手动上传作品）/ needs_manual（三振出局）/
        submitted_subjective（作品题已交卷，等老师评分，重交无意义）。
        其余状态（done/failed）一律以平台自己的 pass 为准，绝不因缓存漏刷。
        """
        if not self.enabled or self.ttl <= 0:
            return ""
        rec = self.data["leaves"].get(str(leaf_id))
        if not isinstance(rec, dict) or rec.get("status") not in self.SKIP_STATUSES:
            return ""
        try:
            ts = float(rec.get("ts") or 0)
        except (TypeError, ValueError):
            return ""
        if ts > 0 and (time.time() - ts) < self.ttl:
            return str(rec.get("status"))
        return ""

    def is_cached_unsupported(self, leaf_id) -> bool:
        """这个叶子是否在有效期内被判定过「本地做不完」（跳过类）。"""
        return bool(self.cached_status(leaf_id))

    # ---------------- 节级「真播重做无效」记忆 ----------------
    # 背景：某节所有叶子都做完了、目录里那个圈仍是白的，主流程会「回退真实
    # 播放把整节重做一遍」（rate=1.0 / 不拖动进度条），一节要白耗 1.5~16 分钟。
    # 实测 2026-11-23 ~ 11-25 共 34 次回退，点亮 0 次——圈白跟播放方式无关
    # （该节末尾是「讨论页只能标记已看」/「自评表 Review & check」这类项，
    #  平台不把它算进节完成度）。所以在本地记一笔，有效期内不再对该节重做。
    def retry_burned(self, micro_key) -> bool:
        """该节是否已经试过「真播重做」且圈仍不蓝（有效期内）。"""
        if not self.enabled or self.ttl <= 0:
            return False
        rec = (self.data.get("micros") or {}).get(str(micro_key))
        if not isinstance(rec, dict):
            return False
        try:
            ts = float(rec.get("ts") or 0)
        except (TypeError, ValueError):
            return False
        return ts > 0 and (time.time() - ts) < self.ttl

    @_update
    def burn_retry(self, micro_key, name: str = ""):
        """记下「这一节真播重做也没点亮」，后续轮次不再浪费时长。"""
        if not self.enabled:
            return
        micros = self.data.get("micros")
        if not isinstance(micros, dict):
            micros = {}
            self.data["micros"] = micros
        micros[str(micro_key)] = {
            "ts": time.time(),
            "name": str(name or "")[:60],
        }
        self.data["updated_at"] = time.time()
        self._save()

    @_update
    def reset_retry_burns(self) -> int:
        """清空「真播重做无效」记忆（平台改版后想再试一次时用）。"""
        n = len(self.data.get("micros") or {})
        if n:
            self.data["micros"] = {}
            self.data["updated_at"] = time.time()
            self._save()
        return n

    @property
    def burned_count(self) -> int:
        return len(self.data.get("micros") or {})

    @_update
    def mark(self, leaf_id, status: str, name: str = ""):
        """每处理完一个叶子就增量落盘，崩溃也能从本地状态续跑。"""
        if not self.enabled:
            return
        rec = {
            "status": str(status),
            "ts": time.time(),
            "name": str(name or "")[:60],
        }
        old = self.data["leaves"].get(str(leaf_id))
        if isinstance(old, dict) and "fails" in old:
            count = _failure_count(old)
            if old["fails"]:  # 旧格式省略数值 0，字符串 "0" 则转为整数。
                rec["fails"] = count      # 保留历史失败计数
        self.data["leaves"][str(leaf_id)] = rec
        self.data["updated_at"] = time.time()
        self._save()

    def count_fail(self, leaf_id, name: str = "") -> int:
        """兼容原有单纯计数接口，达到阈值也只记 incomplete。"""
        result = self._record_failure(leaf_id, name, classify=False)
        return False if result is False else result.count

    def record_quiz_failure(self, leaf_id, name: str = "") -> FailureUpdate | None:
        """合并计次和人工处理判定。更新失败时返回 None，调用方不能补写。"""
        result = self._record_failure(leaf_id, name, classify=True)
        return None if result is False else result

    @partial(_update, in_memory=True)
    def _record_failure(self, leaf_id, name, *, classify: bool) -> FailureUpdate:
        """锁内使用最新计数，一次替换同时发布计数和最终状态。

        满分 3 振：历史失败现场（dump）预置 2 振 + 运行中每次失败 +1，
        累计 ≥ 3 时 AI 入口记 needs_manual，跳过不再无限重做。
        """
        key = str(leaf_id)
        old = self.data["leaves"].get(key)
        rec = dict(old) if isinstance(old, dict) else {}
        count = _failure_count(rec) + 1
        manual = classify and count >= 3
        rec["status"] = "needs_manual" if manual else "incomplete"
        rec["ts"] = time.time()
        if not classify and not name:
            name = rec.get("name")
        rec["name"] = str(name or "")[:60]
        rec["fails"] = count
        self.data["leaves"][key] = rec
        self.data["updated_at"] = time.time()
        self._save()
        return FailureUpdate(count, manual)

    def seed_fails_from_dumps(self, dump_dir, log=None) -> int:
        """把历史失败现场（output/incomplete_*.json）折算成失败计数。

        现场 dump 是过去失败的铁证：这些叶子已经反复重做过、圈仍不蓝。
        给它们预置 2 振在身——本次运行若再次失败立即三振出局（needs_manual）；
        若题型已被新代码修复则正常做完、不计振、不受影响。
        幂等：重复调用不会叠加（只升到 2，不往上加）。
        """
        if not self.enabled:
            return 0
        # 现场沿用文件名作为证据。先完整扫描，再锁内重读进度并合并。
        logger = log or self.log
        try:
            keys = _history_keys(dump_dir)
        except OSError as exc:
            if logger:
                logger.warning(f"历史失败现场扫描失败 ({type(exc).__name__})")
            return False
        if not keys:
            return 0
        count = self._seed_history(keys)
        if count and logger:
            logger.info(f"检测到 {count} 个历史失败现场：已预置 2 振在身，"
                        "再失败 1 次即出局跳过")
        return count

    @_update
    def _seed_history(self, keys: list[str]) -> int:
        leaves = self.data["leaves"]
        now = time.time()
        count = 0
        for key in keys:
            rec = leaves.setdefault(key, {})
            if not isinstance(rec, dict):
                raise ValueError("invalid progress record")
            if _failure_count(rec) >= 2:
                continue
            rec["fails"] = 2
            rec.setdefault("status", "incomplete")
            rec.setdefault("name", "")
            # 历史现场不能延长已有跳过判定的有效期。
            if rec["status"] not in self.SKIP_STATUSES:
                rec["ts"] = now
            count += 1
        if count:
            self.data["updated_at"] = now
            self._save()
        return count

    @_update
    def reset_manual(self) -> int:
        """解除全部 needs_manual（三振出局）标记，让这些叶子重新尝试。

        修好对应题型后用（--retry-manual）；失败计数保留，
        若再次失败会很快重新出局，不会回到无限重做。
        """
        n = 0
        for key, rec in self.data["leaves"].items():
            if isinstance(rec, dict) and rec.get("status") == "needs_manual":
                rec["status"] = "incomplete"
                rec["ts"] = time.time()
                n += 1
        if n:
            self.data["updated_at"] = time.time()
            self._save()
        return n

    @_update
    def reset_pc_unsupported(self) -> int:
        """解除全部 unsupported_pc（判成「PC 端做不了」）标记。

        新版本对这类页面会先试「标记已看」；之前被跳过的项需要清掉缓存
        才会重新打开（--retry-pc）。
        """
        n = 0
        for key, rec in self.data["leaves"].items():
            if isinstance(rec, dict) and rec.get("status") == "unsupported_pc":
                rec["status"] = "incomplete"
                rec["ts"] = time.time()
                n += 1
        if n:
            self.data["updated_at"] = time.time()
            self._save()
        return n

    @_update
    def clear(self):
        self.data.update(updated_at=time.time(), leaves={})
        self.data.pop("micros", None)
        self._save()

    @property
    def cached_unsupported_count(self) -> int:
        return sum(1 for r in self.data["leaves"].values()
                   if isinstance(r, dict) and r.get("status") == "unsupported_pc")
