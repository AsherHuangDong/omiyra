# -*- coding: utf-8 -*-
"""待跑队列（v1.12）。

为什么要有它：追更任务是**单进程**跑的（一个 worker 跑一批条目），运行期间
再点「添加」如果直接起第二个进程，两个 worker 会抢同一份 `.work` 中间件、
同一份日志和同一批下载分片。所以运行中新增的条目不进第二个进程，先进这个
队列，等当前这一轮结束由界面接上——用户感觉是「加完就能接着追」，实现上
始终只有一个 worker。

队列只存 id（条目本身已经在 watchlist.json 里），所以队列丢了也不会丢数据：
重启后点一次「开始追更」照样跑。
"""
from __future__ import annotations


def add(queue: list[str], item_id: str) -> list[str]:
    """入队（返回新列表）。空 id 忽略，同一个 id 不重复排队。"""
    item_id = str(item_id or "").strip()
    out = [str(x) for x in (queue or []) if str(x or "").strip()]
    if item_id and item_id not in out:
        out.append(item_id)
    return out


def take(queue: list[str]) -> tuple[str, list[str]]:
    """取队首：返回 (id, 剩下的队列)。队列空时返回 ("", [])。"""
    rest = [str(x) for x in (queue or []) if str(x or "").strip()]
    if not rest:
        return "", []
    return rest[0], rest[1:]


def drop(queue: list[str], item_id: str) -> list[str]:
    """把一条从队列里拿掉（条目被删掉时用）。"""
    item_id = str(item_id or "")
    return [str(x) for x in (queue or []) if str(x or "") != item_id]


def clear(queue: list[str] | None = None) -> list[str]:
    """清空（停止任务时用）。"""
    return []


def label(queue: list[str], items: list[dict], limit: int = 2) -> str:
    """给状态栏用的一句话：排队 2 条：甲、乙。"""
    ids = [str(x) for x in (queue or []) if str(x or "").strip()]
    if not ids:
        return ""
    names = []
    by_id = {str(i.get("id") or ""): i for i in (items or [])}
    for item_id in ids[:limit]:
        item = by_id.get(item_id) or {}
        names.append(str(item.get("name") or item_id))
    more = f" 等 {len(ids)} 条" if len(ids) > limit else ""
    return f"排队 {len(ids)} 条：{'、'.join(names)}{more}"
