"""条目「现在到底是什么状态」的唯一口径 —— 只读，不改任何表。

为什么单独一个模块：同一件事（"昨天是不是有失败、有几条"）在总览卡、
任务页页脚、运行监控三处各自算过一次，用的是三种口径（任务行累计 /
近 200 行状态分布 / 本轮统计），于是 18 / 8 / 5 三个数字同屏，用户不知道
该信哪个、也不知道点进去会落到哪。

现在的规则只有一条：**按条目去重**，每个条目取它最近一条 item 任务的状态，
`FAILED / NEEDS_ATTENTION / NEEDS_RECOVERY` 记为「失败待处理」；同一条目在
多个片源上都失败只算一条（这正是"18 条"里多出来的那部分）。没有任务记录的
条目（旧版本、手改清单）回落到 `last_result` 的失败前缀。

配套：`item_state()` 给清单页的状态筛选用，`display_note()` 统一「上次结果」
列的写法——本地集数比源还多时，不允许再显示"已是最新"。
"""
from __future__ import annotations

import sqlite3
from typing import Any

# 与引擎/任务状态机一致：这三种都要人管
FAILED_STATUSES = ("FAILED", "NEEDS_ATTENTION", "NEEDS_RECOVERY")

# `last_result` 里算「失败」的前缀（run_item 与 run_all 的兜底都写这几种）
FAILURE_PREFIXES = ("失败：", "检查失败", "频道搜索失败", "下载失败", "合并失败")

# 技术原文 → 人话。只在前缀命中时替换，别把用户自己写进备注的话改掉。
_PLAIN = (
    ("打开会话存储失败", "Telegram 会话库被下载器占用（关掉下载器或稍后重试即可）"),
    ("open bolt: timeout", "Telegram 会话库被下载器占用（关掉下载器或稍后重试即可）"),
    ("Max retries exceeded", "站点连不上（网络或站点临时故障）"),
)

# 清单页状态筛选的四档（界面文案 → 判定键）
STATE_FILTERS = ("全部", "失败待处理", "待更新", "本地领先", "已停用")


def humanize_note(text: str) -> str:
    """把技术串换成一句人话；不认识的原文原样返回（不丢证据）。"""
    text = str(text or "").strip()
    if not text:
        return ""
    for needle, plain in _PLAIN:
        if needle.lower() in text.lower():
            return plain
    return text


def is_failure_note(text: str) -> bool:
    text = str(text or "").strip()
    return any(text.startswith(p) for p in FAILURE_PREFIXES)


def latest_item_tasks(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """每个条目最近一条 item 任务（按 id 倒序取第一条）。

    表不存在 / 旧库没有 item_id 时返回空字典，调用方回落到 `last_result`。
    """
    try:
        rows = conn.execute(
            "SELECT id, item_id, status, status_note, created_at FROM task "
            "WHERE task_type='item' AND item_id<>'' ORDER BY id DESC").fetchall()
    except sqlite3.Error:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        item_id = str(r["item_id"] or "")
        if item_id and item_id not in out:
            out[item_id] = {
                "task_id": str(r["id"] or ""),
                "status": str(r["status"] or ""),
                "note": str(r["status_note"] or ""),
                "at": str(r["created_at"] or ""),
            }
    return out


def failure_entries(conn: sqlite3.Connection, cfg: dict) -> list[dict]:
    """当前失败待处理的条目（每个条目一条，原因取人话）。

    判定顺序：
    1. 最近一条 item 任务是失败态 → 失败，原因用任务备注（如"频道搜索失败"）；
    2. 没有任务记录时看清单里的 `last_result` 前缀。
    """
    tasks = latest_item_tasks(conn)
    out: list[dict] = []
    for item in (cfg.get("items") or []):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        task = tasks.get(item_id) or {}
        note = humanize_note(item.get("last_result") or "")
        if str(task.get("status") or "") in FAILED_STATUSES:
            out.append({
                "id": item_id,
                "name": str(item.get("name") or ""),
                "note": humanize_note(task.get("note") or "") or note or "运行失败",
                "at": str(task.get("at") or "") or str(item.get("last_check") or ""),
                "origin": "task",
            })
        elif is_failure_note(note):
            out.append({
                "id": item_id,
                "name": str(item.get("name") or ""),
                "note": note,
                "at": str(item.get("last_check") or ""),
                "origin": "note",
            })
    return out


def failure_summary(conn: sqlite3.Connection, cfg: dict) -> dict:
    """三处界面共用的唯一失败口径：条数、条目明细、按原因归类。"""
    entries = failure_entries(conn, cfg)
    reasons: dict[str, int] = {}
    for e in entries:
        key = str(e.get("note") or "运行失败")
        reasons[key] = reasons.get(key, 0) + 1
    return {"count": len(entries), "items": entries, "reasons": reasons}


def item_state(item: dict) -> str:
    """一个条目该归哪一档：failure / off / behind / ahead / latest / waiting。

    失败优先于其它——停用的条目也会失败，用户仍要能看到"它上次跑挂了"。
    """
    have = int(item.get("have_upto") or 0)
    latest = int(item.get("source_latest") or 0)
    if is_failure_note(item.get("last_result") or ""):
        return "failure"
    if not item.get("enabled"):
        return "off"
    if latest and have > latest:
        return "ahead"
    if latest and latest > have:
        return "behind"
    if latest and latest == have:
        return "latest"
    return "waiting"


def ahead_text(have: int, latest: int) -> str:
    """本地比源多时的唯一写法（清单、监控、日志共用同一句）。"""
    return f"本地领先 {max(0, int(have) - int(latest))} 集（源只到第 {int(latest)} 集）"


def display_note(item: dict) -> str:
    """清单「上次结果」列该显示什么。

    `last_result` 是上次运行当时写下的，源回退/换源之后就会和旁边的集数
    自相矛盾（本地 6 集、源最新 3 集，却写着"已是最新"）。这里按当下的两个
    数字重算，数字对不上就不允许说"已是最新"。
    """
    have = int(item.get("have_upto") or 0)
    latest = int(item.get("source_latest") or 0)
    note = humanize_note(item.get("last_result") or item.get("note") or "")
    if latest and have > latest:
        return ahead_text(have, latest)
    if latest and latest == have and note.startswith("本地领先"):
        return "已是最新"
    return note


def filter_items(items: list[dict], keyword: str = "", state: str = "全部") -> list[dict]:
    """清单页的检索：关键词匹配剧名 / 来源 / 地址，状态按 `item_state` 分档。"""
    kw = str(keyword or "").strip().lower()
    out = []
    for item in items:
        if kw:
            hay = " ".join(str(item.get(k) or "") for k in (
                "name", "source_title", "url", "telegram_chat", "source_id", "match"))
            if kw not in hay.lower():
                continue
        if state and state != "全部":
            st = item_state(item)
            if state == "失败待处理" and st != "failure":
                continue
            if state == "待更新" and st != "behind":
                continue
            if state == "本地领先" and st != "ahead":
                continue
            # 停用是条目自身的开关，不跟"上次跑挂了"二选一
            if state == "已停用" and item.get("enabled"):
                continue
        out.append(item)
    return out
