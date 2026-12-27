"""U3：自动检查写活动流的判定（`engine/source_events.py`）。

跑法：python tests\test_source_events.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine import source_events as se  # noqa: E402

FAILS = 0
TOTAL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAILS, TOTAL
    TOTAL += 1
    if not cond:
        FAILS += 1
        print(f"  FAIL {name} {detail}")


def ev(*a, **kw):
    return se.check_event(*a, **kw)


# ---------------------------------------------------------------- A 失败侧
def test_failures() -> None:
    got = ev("ready", "error", 0, "柚子短剧", "连接超时")
    check("A1 首次失败记录", got is not None)
    check("A2 失败级别 warn", got and got["level"] == "warn")
    check("A3 消息带名字与原因", got and "柚子短剧" in got["message"] and "连接超时" in got["message"])
    check("A4 事件类型", got and got["event_type"] == se.EVENT_TYPE)

    check("A5 一直失败不重复记", ev("error", "error", 0, "柚子短剧", "又超时") is None)
    check("A6 一直 invalid 不重复记", ev("invalid", "invalid", 0, "某源", "没配剧名") is None)

    got = ev("ready", "invalid", 0, "某源", "配置不全")
    check("A7 ready→invalid 记一条", got is not None and got["level"] == "warn")
    check("A8 没给原因就写状态名", "invalid" in (ev("ready", "invalid", 0, "某源", "") or {})["message"])

    got = ev("", "error", 0, "新源", "")
    check("A9 从没检查过就失败要记", got is not None)

    got = ev("error", "error", 5, "某源", "")
    check("A10 坏着但发现新内容也不记（先报故障）", got is None)


# ---------------------------------------------------------------- B 恢复与正常
def test_recovery_and_normal() -> None:
    got = ev("error", "ready", 0, "柚子短剧", "取到 1 条")
    check("B1 失败后恢复记一条", got is not None)
    check("B2 恢复级别 info", got and got["level"] == "info")
    check("B3 恢复消息含'恢复正常'", got and "恢复正常" in got["message"])
    check("B4 恢复消息带说明", got and "取到 1 条" in got["message"])

    got = ev("invalid", "empty", 0, "某源", "没取到内容")
    check("B5 invalid→empty 也算恢复", got is not None and "恢复正常" in got["message"])

    got = ev("error", "ready", 3, "某源", "取到 3 条")
    check("B6 恢复+新内容合成一条", got is not None)
    check("B7 合成消息含两项", got and "恢复正常" in got["message"] and "新内容 3 条" in got["message"])

    got = ev("ready", "ready", 2, "某源", "取到 2 条")
    check("B8 有新内容记一条", got is not None)
    check("B9 新内容消息", got and got["message"] == "自动检查「某源」新内容 2 条")
    check("B10 新内容级别 info", got and got["level"] == "info")

    check("B11 ready 无新内容不记", ev("ready", "ready", 0, "某源", "取到 5 条") is None)
    check("B12 ready→empty 不记", ev("ready", "empty", 0, "某源", "") is None)
    check("B13 empty→ready 不记", ev("empty", "ready", 0, "某源", "") is None)
    check("B14 empty→empty 不记", ev("empty", "empty", 0, "某源", "") is None)


# ---------------------------------------------------------------- C 边界
def test_edges() -> None:
    check("C1 名字空用'来源'", "来源" in (ev("ready", "ready", 1, "", "") or {}).get("message", ""))
    check("C2 名字两端空白会被去掉", "「某源」" in (ev("", "ready", 1, "  某源  ", "") or {})["message"])
    check("C3 new_count 传 None 当 0", ev("ready", "ready", None, "某源", "") is None)
    check("C4 new_count 传字符串数字也行", (ev("ready", "ready", "4", "某源", "") or {}).get("message", "").endswith("4 条"))
    check("C5 状态两端空白容忍", ev(" ready ", " ready ", 0, "某源", "") is None)
    check("C6 空状态 + 空新内容不记", ev("", "", 0, "某源", "") is None)
    check("C7 返回值只有三个键", set((ev("ready", "ready", 1, "x", "") or {}).keys()) == {"level", "event_type", "message"})


def main() -> int:
    test_failures()
    test_recovery_and_normal()
    test_edges()
    print(f"共 {TOTAL} 项，失败 {FAILS} 项")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
