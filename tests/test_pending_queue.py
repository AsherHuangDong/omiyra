# -*- coding: utf-8 -*-
"""待跑队列（v1.12）：运行中新增的条目排队，本轮结束由界面接上。

纯逻辑测试（engine/pending.py）；界面接线在 `.work/probe_pending_queue.py` 里
用真 App 验证（桩掉 running_pid 与 start_task，不启动 worker）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import pending  # noqa: E402

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


# --- 入队 ----------------------------------------------------------------
q = pending.add([], "a")
check("空队列加一条", q == ["a"], str(q))
q = pending.add(q, "b")
check("顺序追加", q == ["a", "b"], str(q))
q = pending.add(q, "a")
check("同一个 id 不重复排队", q == ["a", "b"], str(q))
q = pending.add(q, "   ")
check("空 id 被忽略", q == ["a", "b"], str(q))
q = pending.add(q, 123)
check("数字 id 转成字符串", q == ["a", "b", "123"], str(q))

# --- 出队 ----------------------------------------------------------------
first, rest = pending.take(["a", "b"])
check("取队首", (first, rest) == ("a", ["b"]), str((first, rest)))
first, rest = pending.take([])
check("空队列取队首不炸", (first, rest) == ("", []), str((first, rest)))

# --- 单独移除 / 清空 -----------------------------------------------------
check("移除中间一条", pending.drop(["a", "b", "c"], "b") == ["a", "c"])
check("移除不存在的 id 不变", pending.drop(["a"], "zzz") == ["a"])
check("清空", pending.clear(["a", "b"]) == [])
check("清空 None 也不炸", pending.clear(None) == [])

# --- 状态栏文案 ----------------------------------------------------------
items = [{"id": "a", "name": "甲剧"}, {"id": "b", "name": "乙剧"}, {"id": "c", "name": "丙剧"}]
check("空队列没有文案", pending.label([], items) == "")
check("一条的文案", pending.label(["a"], items) == "排队 1 条：甲剧", pending.label(["a"], items))
check("超过 limit 时写总数",
      pending.label(["a", "b", "c"], items) == "排队 3 条：甲剧、乙剧 等 3 条",
      pending.label(["a", "b", "c"], items))
check("条目已被删掉时退回 id", pending.label(["zzz"], items) == "排队 1 条：zzz",
      pending.label(["zzz"], items))
check("limit=1 只列第一条", pending.label(["a", "b"], items, limit=1) == "排队 2 条：甲剧 等 2 条",
      pending.label(["a", "b"], items, limit=1))

# --- 顺序语义：先加的先跑 ------------------------------------------------
q = []
for item_id in ("first", "second", "third"):
    q = pending.add(q, item_id)
order = []
while q:
    item_id, q = pending.take(q)
    order.append(item_id)
check("先加先跑", order == ["first", "second", "third"], str(order))

print()
if fails:
    print(f"{len(fails)} 项失败：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
