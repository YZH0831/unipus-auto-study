# -*- coding: utf-8 -*-
"""U校园 AI 版内容/解析的加解密（复刻前端 K()）。

实测（2026-11-06）：
    content 接口的 content 字段     → 密文，解密后是题目 JSON
    submit 接口返回的 analysis 字段 → 密文，解密后含标准答案

前端原文：
    const K = (e, t) => {
      if (!e.startsWith("unipus.")) return e;
      const s = e.slice(7);
      const n = CryptoJS.enc.Utf8.parse("1a2b3c4d" + t);
      const r = CryptoJS.enc.Hex.parse(s);
      return CryptoJS.AES.decrypt(CryptoJS.enc.Base64.stringify(r), n,
               {mode: ECB, padding: ZeroPadding}).toString(Utf8);
    }

key = "1a2b3c4d" + t，t 是接口返回的 k（content 用 k，analysis 用 dayKey）。
注意：代码不做补齐，密钥字节长度必须恰好是 16/24/32 之一。
"""
import json
import logging

_log = logging.getLogger(__name__)
_PREFIX = "unipus."


def _fail(reason, log=None):
    """统一失败出口：不再静默 None，日志只记长度/类型，不泄露原文。"""
    msg = f"[decrypt] 解密失败：{reason}"
    if log is not None:
        log.warning(msg)
    else:
        _log.warning(msg)
    return None


def decrypt(text, k="", log=None):
    """解密 unipus.<hex>；失败返回 None 并输出可诊断原因。"""
    if not text or not isinstance(text, str):
        return _fail("密文为空或类型不是 str", log)
    if not text.startswith(_PREFIX):
        return text                      # 明文直接返回
    key = ("1a2b3c4d" + (k or "")).encode("utf-8")
    if len(key) not in (16, 24, 32):
        return _fail(f"密钥字节长度 {len(key)} 非 16/24/32"
                     f"（k 长度 {len(k or '')}）——平台可能改版", log)
    try:
        raw = bytes.fromhex(text[len(_PREFIX):])
    except ValueError:
        return _fail(f"密文 hex 非法（hex 长度 {len(text) - len(_PREFIX)}）", log)
    try:
        from Crypto.Cipher import AES
    except ImportError:
        return _fail("缺少 pycryptodome，请执行 pip install pycryptodome", log)
    try:
        plain = AES.new(key, AES.MODE_ECB).decrypt(raw).rstrip(b"\x00")
        return plain.decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        return _fail(f"AES 解密异常 {type(exc).__name__}（密文长度 {len(raw)}）", log)


def parse_answers(analysis_cipher, day_key):
    """从 submit 返回的 analysis 解出标准答案。

    返回 {quesId: {"answers": [...]}}；解析不出返回 {}。
    实测明文形如：
        [{"id":..., "answer":"{\\"children\\":[{\\"answers\\":[\\"A\\",\\"C\\"]}]}",
          "quesId":"1314..."}]
    """
    plain = decrypt(analysis_cipher, day_key)
    if not plain:
        return {}
    try:
        items = json.loads(plain)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for it in items if isinstance(items, list) else []:
        qid = str(it.get("quesId") or it.get("id") or "")
        raw = it.get("answer")
        ans = []
        if isinstance(raw, str) and raw.strip():
            try:
                obj = json.loads(raw)
            except Exception:  # noqa: BLE001
                obj = None
            if isinstance(obj, dict):
                for child in (obj.get("children") or []):
                    a = child.get("answers")
                    if isinstance(a, list):
                        ans.extend(str(x) for x in a)
                    elif isinstance(a, str) and a:
                        ans.append(a)
            elif isinstance(obj, list):
                ans = [str(x) for x in obj]
        if not ans and isinstance(it.get("answers"), list):
            ans = [str(x) for x in it["answers"]]
        if qid or ans:
            out[qid or f"idx{len(out)}"] = {"answers": ans}
    return out


def first_answer_list(answers_map):
    """取第一个含答案的列表（单题页面够用）。"""
    for v in (answers_map or {}).values():
        if v.get("answers"):
            return v["answers"]
    return []


def parse_answer_blocks(analysis_cipher, day_key):
    """按题目/空位分组解析标准答案，解决多题页只存第一题的问题。

    analysis 明文里每个 item 是一道 quesId，item.answer 是 JSON 串，
    其中 children[*].answers 是该题各空/各子问的答案。返回：

        [
          ["A", "C"],          # 第 1 题(或第 1 组)的答案
          ["B"],               # 第 2 题的答案
          ...
        ]

    每个 block 就是一道题/一个空的候选答案（可能多个同义写法）。
    这样重做时能按下标精确对应，而不再把多题答案压成一个扁平列表。
    解析不出返回 []。
    """
    plain = decrypt(analysis_cipher, day_key)
    if not plain:
        return []
    try:
        items = json.loads(plain)
    except Exception:  # noqa: BLE001
        return []
    blocks = []
    for it in items if isinstance(items, list) else []:
        raw = it.get("answer")
        obj = None
        if isinstance(raw, str) and raw.strip():
            try:
                obj = json.loads(raw)
            except Exception:  # noqa: BLE001
                obj = None
        elif isinstance(raw, dict):
            obj = raw
        group = []
        if isinstance(obj, dict):
            children = obj.get("children") or []
            for child in children:
                a = child.get("answers")
                if isinstance(a, list):
                    vals = [str(x).strip() for x in a if str(x).strip()]
                elif isinstance(a, str) and a.strip():
                    vals = [a.strip()]
                else:
                    vals = []
                if vals:
                    group.append(vals)
            if not group:
                a = obj.get("answers")
                if isinstance(a, list):
                    group = [[str(x).strip() for x in a if str(x).strip()]]
        elif isinstance(obj, list):
            for a in obj:
                if isinstance(a, list):
                    vals = [str(x).strip() for x in a if str(x).strip()]
                elif isinstance(a, str) and a.strip():
                    vals = [a.strip()]
                else:
                    vals = []
                if vals:
                    group.append(vals)
        if not group and isinstance(it.get("answers"), list):
            vals = [str(x).strip() for x in it["answers"] if str(x).strip()]
            if vals:
                group = [vals]
        # 单题单组：group 就是该题答案列表 → 作为一个 block；
        # 单题多组(children 多个)：每个 child 是一个独立的空 → 各自成 block。
        blocks.extend(group)
    return blocks

def parse_sequence_order(analysis_cipher, day_key):
    """解析排序/人物匹配题的标准答案。

    明文形如：
      {"children":[{"answers":["A"]},{"answers":["C"]}, ...]}
    → 返回 ["A", "C", "D", "B", "E"]（位置 i 应该放的选项字母）
    """
    plain = decrypt(analysis_cipher, day_key)
    if not plain:
        return []
    import json as _json
    try:
        items = _json.loads(plain)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        raw = it.get("answer")
        try:
            obj = _json.loads(raw) if isinstance(raw, str) else raw
        except Exception:  # noqa: BLE001
            obj = None
        for child in (obj or {}).get("children") or [] if isinstance(obj, dict) else []:
            a = (child or {}).get("answers") or []
            if a:
                out.append(str(a[0]).strip().upper()[:1])
        if out:
            break
    return out

