# -*- coding: utf-8 -*-
"""
工具调用层（模拟 API）
======================
赛题的「工具调用」在这里落地：查个人余额不是让大模型猜，而是先验证身份、再调接口、最后把 JSON 组织成一句人话。

三条硬规则：
1) 未经身份验证不得返回任何个人数据（校验学号 + 4 位验证码）；
2) 返回给前端的永远是脱敏数据（姓名打码、学号打码）；
3) 每次调用写审计日志 logs/tool_calls.jsonl，可追溯谁在什么时候查了什么。

演示账号（模拟数据，不对应任何真人）：
    学号 20230101 / 验证码 0101 → 张*同学，余额 38.50 元
    学号 20230102 / 验证码 0102 → 李*同学，余额 12.00 元
"""

import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
LOGS = BASE / "logs"
LOGS.mkdir(exist_ok=True)

DEMO = {
    "20230101": {
        "name": "张*同学", "code": "0101", "balance": 38.50,
        "timetable": {
            "周一": ["08:00 高等数学 A1（A101）", "14:00 大学英语（B203）"],
            "周二": ["10:00 数据结构（C305）"],
            "周三": ["08:00 高等数学 A1（A101）", "16:00 体育（体育馆）"],
            "周四": ["10:00 数据结构实验（机房 2）"],
            "周五": ["14:00 形势与政策（D401）"],
        },
    },
    "20230102": {
        "name": "李*同学", "code": "0102", "balance": 12.00,
        "timetable": {"周一": ["08:00 线性代数（B102）"], "周三": ["10:00 程序设计（机房 1）"]},
    },
}

_lock = threading.Lock()
_tokens = {}  # token -> student_id


def _audit(rec):
    with _lock:
        with (LOGS / "tool_calls.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def verify(student_id: str, code: str):
    """身份校验：返回 token 或 (None, 原因)。"""
    sid = re.sub(r"\D", "", student_id or "")
    row = DEMO.get(sid)
    if not row:
        _audit({"at": datetime.now().isoformat(timespec="seconds"), "action": "verify",
                "student_id": _mask(sid), "ok": False, "reason": "学号不存在"})
        return None, "学号不在演示名单内（演示账号：20230101 / 20230102）"
    if (code or "").strip() != row["code"]:
        _audit({"at": datetime.now().isoformat(timespec="seconds"), "action": "verify",
                "student_id": _mask(sid), "ok": False, "reason": "验证码错误"})
        return None, "验证码不正确，请核对后重试"
    tok = uuid.uuid4().hex[:16]
    with _lock:
        _tokens[tok] = sid
    _audit({"at": datetime.now().isoformat(timespec="seconds"), "action": "verify",
            "student_id": _mask(sid), "ok": True})
    return {"token": tok, "name": row["name"], "masked_id": _mask(sid)}, None


def _mask(sid: str) -> str:
    return (sid[:4] + "****" + sid[-2:]) if len(sid) >= 6 else "****"


def _who(token):
    sid = _tokens.get(token or "")
    if not sid:
        raise PermissionError("token 无效或已过期，请重新验证身份")
    return sid, DEMO[sid]


def query_card_balance(token: str):
    sid, row = _who(token)
    _audit({"at": datetime.now().isoformat(timespec="seconds"), "action": "card_balance",
            "student_id": _mask(sid), "ok": True})
    return {
        "tool": "query_card_balance",
        "student": row["name"],
        "masked_id": _mask(sid),
        "balance": row["balance"],
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "note": "模拟接口，数据仅用于演示；真实系统须对接校园卡中心并有完整审计。",
    }


def query_timetable(token: str, weekday: str = ""):
    sid, row = _who(token)
    wd = weekday or ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][datetime.now().weekday()]
    _audit({"at": datetime.now().isoformat(timespec="seconds"), "action": "timetable",
            "student_id": _mask(sid), "day": wd, "ok": True})
    return {
        "tool": "query_timetable",
        "student": row["name"],
        "masked_id": _mask(sid),
        "weekday": wd,
        "courses": row["timetable"].get(wd, []),
        "note": "模拟接口，课程数据仅用于演示。",
    }
