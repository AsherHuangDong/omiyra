"""自动来源检查之后，这一次值得不值得往活动流里记一条 —— 纯函数，不读写库。

背景（U3）：自动检查默认每 15 分钟～每天跑一次。如果每次都往 `activity_log` 写一条，
一天最多近百条，总览页的「最近活动」会被"检查了、没有问题"挤满，真正要看的事件
（失败、恢复、发现新集）反而翻不到。所以这里只认两种有信息量的变化：

1. 状态**变了**：从可用变失败（记 warn）、从失败恢复正常（记 info）；
   一直失败就一直不记——同一条故障不该每 15 分钟刷一遍。
2. **发现了新内容**：写进索引库的条目里，有上次索引里没有的（new_count > 0）。

`ready → empty`、`empty → ready` 这类正常侧的状态来回不算变化，不记。

调用方（`gui.py::_on_source_checked`）负责算 `new_count`（upsert 前先查已有 id），
本模块只回答"要不要记、记什么级别、写哪句话"。
"""
from __future__ import annotations

from typing import Optional

# 这两种状态算"出了问题"，值得 warn 一次（且只在状态变化时）
BAD_STATUSES = ("error", "invalid")

EVENT_TYPE = "source_check"


def check_event(prev_status: str, status: str, new_count: int,
                source_name: str, detail: str = "") -> Optional[dict]:
    """返回要写进活动流的一条（level / event_type / message），不值得记就返回 None。

    `prev_status` 是这次检查**之前**库里的状态（第一次检查时为空串）；
    `detail` 一般是报错文本或"取到 N 条"，只用在失败/恢复两种消息里。
    """
    prev = (prev_status or "").strip()
    cur = (status or "").strip()
    name = (source_name or "").strip() or "来源"
    why = (detail or "").strip()

    if cur in BAD_STATUSES:
        if prev == cur:
            return None                      # 一直坏着：不重复刷
        return {
            "level": "warn",
            "event_type": EVENT_TYPE,
            "message": f"自动检查「{name}」失败：{why or cur}",
        }

    bits: list[str] = []
    if prev in BAD_STATUSES:
        bits.append("恢复正常")
    if int(new_count or 0) > 0:
        bits.append(f"新内容 {int(new_count)} 条")
    if not bits:
        return None
    message = f"自动检查「{name}」" + "，".join(bits)
    if prev in BAD_STATUSES and why:
        message += f"（{why}）"
    return {"level": "info", "event_type": EVENT_TYPE, "message": message}
