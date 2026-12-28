"""总览页的数据聚合 —— 只读，不改任何表。

为什么单独一个模块：总览要同时看媒体库、任务、活动、来源四张表，
把这些 SQL 写进 `gui.py` 会让界面层开始懂 schema；写成纯函数就能脱开
界面单测（`tests/test_ui_overview.py` 用临时库直接调）。

约束：
- 全部只读（只有 SELECT 与 `list_*` 读函数），不写库、不动文件；
- 表不存在/库没初始化时返回空结构而不是抛异常，界面只显示"还没有数据"；
- 这里的统计口径与各页面一致：任务三桶、媒体库"资产/文件/缺失"与媒体库页相同。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from engine.status import FAILED_STATUSES

# 任务状态三桶（与 domain/task.py 的语义对齐，但这里不 import 它：
# 总览只是"给人看的分类"，判定仍归状态机）
# 失败桶必须和 engine/status.py 共用同一份定义：曾经这里少了 NEEDS_RECOVERY，
# 结果"文件校验没过"的条目在任务页「失败待处理」筛选里筛不出来、总数也对不上。
RUNNING_STATUSES = ("PREPARING", "DOWNLOADING", "VERIFYING", "ORGANIZING", "PAUSING")
WAITING_STATUSES = ("PENDING", "RETRY_WAIT", "PAUSED")

STATUS_BUCKET_LABELS = {
    "running": "正在执行",
    "waiting": "等待处理",
    "failed": "失败待处理",
}


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    """读一组行；表不存在时返回空列表（旧库/没初始化过的库）。"""
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    except sqlite3.Error:
        return []


def _one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> dict:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else {}


def library_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    """媒体库：资产数、文件数、缺失数、占用字节。

    口径与媒体库页一致：资产 = `asset` 行，文件 = `file_record` 行，
    缺失只认 `file_status='MISSING'`（`mark_missing` 打的标，与
    `storage.library.missing_files` 同一个条件）。
    """
    assets = _one(conn, "SELECT COUNT(*) AS n FROM asset")
    files = _one(conn, "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS b "
                      "FROM file_record")
    missing = _one(conn, "SELECT COUNT(*) AS n FROM file_record WHERE file_status='MISSING'")
    return {
        "assets": int(assets.get("n") or 0),
        "files": int(files.get("n") or 0),
        "missing": int(missing.get("n") or 0),
        "bytes": int(files.get("b") or 0),
    }


def recent_assets(conn: sqlite3.Connection, limit: int = 6) -> list[dict]:
    """最近入库的内容（按 asset.created_at 倒序）。

    不猜"最近新增"的含义：库里唯一的时间戳就是入库时间，
    所以这里只说"最近入库"，界面上也这么写。
    """
    return _rows(conn,
                 "SELECT a.id, a.title, a.season, a.have_upto, a.created_at, "
                 "       (SELECT COUNT(*) FROM file_record f WHERE f.asset_id = a.id) AS files "
                 "FROM asset a ORDER BY a.created_at DESC, a.title LIMIT ?",
                 (int(limit),))


def task_summary(conn: sqlite3.Connection) -> dict[str, int]:
    """任务三桶 + 总计（口径与任务页一致：按 task.status 计数）。"""
    counts = _rows(conn, "SELECT status, COUNT(*) AS n FROM task GROUP BY status")
    by_status = {str(r.get("status") or ""): int(r.get("n") or 0) for r in counts}
    buckets = {
        "running": sum(by_status.get(s, 0) for s in RUNNING_STATUSES),
        "waiting": sum(by_status.get(s, 0) for s in WAITING_STATUSES),
        "failed": sum(by_status.get(s, 0) for s in FAILED_STATUSES),
    }
    buckets["total"] = sum(by_status.values())
    buckets["completed"] = by_status.get("COMPLETED", 0)
    return buckets


def recent_activity(conn: sqlite3.Connection, limit: int = 6) -> list[dict]:
    """最近自动化活动（活动日志最新 N 条）。"""
    return _rows(conn,
                 "SELECT created_at, level, event_type, message FROM activity_log "
                 "ORDER BY id DESC LIMIT ?",
                 (int(limit),))


def source_rows(conn: sqlite3.Connection) -> list[dict]:
    """各来源一行：名称、适配器、启停、上次检查、上次结果。

    只取库里真有的字段；没有 `last_check_at` 就是"还没检查过"，不编造时间。
    """
    rows = _rows(conn,
                 "SELECT id, name, adapter_id, enabled, status, last_check_at, "
                 "       last_error, last_note FROM source "
                 "ORDER BY enabled DESC, name")
    out = []
    for r in rows:
        out.append({
            "id": str(r.get("id") or ""),
            "name": str(r.get("name") or ""),
            "adapter_id": str(r.get("adapter_id") or ""),
            "enabled": bool(r.get("enabled")),
            "status": str(r.get("status") or "unknown"),
            "last_check_at": str(r.get("last_check_at") or ""),
            "last_error": str(r.get("last_error") or ""),
        })
    return out


def watchlist_summary(cfg: dict) -> dict[str, int]:
    """追更清单：启用/总数（只用 cfg["items"]，不读文件）。"""
    items = cfg.get("items") or []
    return {
        "total": len(items),
        "enabled": sum(1 for i in items if i.get("enabled")),
        "auto_merge": sum(1 for i in items if i.get("enabled") and i.get("auto_merge", True)),
    }


def rules_summary(cfg: dict) -> dict[str, int]:
    """规则：总数/启用（配置里 `rules[]`，与规则页同口径）。"""
    rules = cfg.get("rules") or []
    return {
        "total": len(rules),
        "enabled": sum(1 for r in rules if r.get("enabled", True)),
    }


def human_bytes(n: int) -> str:
    """字节数转人话（与界面其它地方一致：1024 进制、两位有效）。"""
    size = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def summarize(conn: sqlite3.Connection, cfg: dict, *, recent: int = 6) -> dict[str, Any]:
    """一次性收齐总览页要的全部数字（一次调用 = 6~8 条只读查询）。"""
    return {
        "library": library_summary(conn),
        "recent_assets": recent_assets(conn, limit=recent),
        "tasks": task_summary(conn),
        "activity": recent_activity(conn, limit=recent),
        "sources": source_rows(conn),
        "watchlist": watchlist_summary(cfg),
        "rules": rules_summary(cfg),
    }
