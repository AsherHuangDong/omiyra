# -*- coding: utf-8 -*-
"""文件操作记录与启动对账（P4）。

解决的问题：`os.replace` 是原子的，但"写临时文件 → 校验 → 替换"这段流程跨多个时刻，
断电或强杀进程会留下"记录写了、文件不知道换没换"的中间态。

处理原则（比什么都重要）：
- 对账**只判断、不修文件**。任何自动删除/移动都可能把用户的片删掉，所以一律不碰；
- 判不准的一律 `NEEDS_RECOVERY`，交给人在界面上确认；
- 只有一种情况可以判"已完成"：临时文件已不存在、目标文件在——这与成功替换后的磁盘状态一致。

状态集合见 docs/06 §6：PLANNED / IN_PROGRESS / TARGET_VERIFIED / COMPLETED / FAILED /
NEEDS_RECOVERY。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from storage import database as db

PLANNED = "PLANNED"
IN_PROGRESS = "IN_PROGRESS"
TARGET_VERIFIED = "TARGET_VERIFIED"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
NEEDS_RECOVERY = "NEEDS_RECOVERY"

OPEN_STATUSES = (PLANNED, IN_PROGRESS, TARGET_VERIFIED)


def _exists(path: Optional[str]) -> bool:
    if not path:
        return False
    try:
        return Path(path).exists()
    except OSError:
        return False


def judge(op: dict) -> tuple[str, str]:
    """按磁盘实况给一条未收尾操作定性。返回 (新状态, 依据)。"""
    target = op.get("target_path")
    temp = op.get("temp_path") or op.get("source_path")
    target_exists = _exists(target)
    temp_exists = _exists(temp)
    temp_is_target = bool(temp) and bool(target) and \
        os.path.normcase(os.path.abspath(str(temp))) == os.path.normcase(os.path.abspath(str(target)))

    if temp and not temp_is_target and not temp_exists and target_exists:
        return COMPLETED, "临时文件已消失且目标存在，与成功替换后的状态一致"
    if not temp and target_exists:
        return NEEDS_RECOVERY, "没有临时文件记录，无法判断目标是否已是新内容"
    if not target_exists and not temp_exists:
        return NEEDS_RECOVERY, "临时文件与目标文件都不在了"
    if temp_exists and target_exists:
        return NEEDS_RECOVERY, "临时文件与目标文件同时存在，无法判断替换是否发生过"
    return NEEDS_RECOVERY, "临时文件在、目标文件不在，旧片可能已丢失"


def reconcile(db_path=None, task_id: str = "") -> dict:
    """扫所有未收尾的文件操作，给出结论。不改动任何文件。

    返回 {"scanned": n, "recovered": [...], "resolved_by_disk": [...]}。
    """
    out: dict = {"scanned": 0, "recovered": [], "resolved_by_disk": []}
    conn = db.open_db(db_path)
    try:
        ops = db.open_file_operations(conn)
        if task_id:
            ops = [o for o in ops if o.get("task_id") == task_id]
        out["scanned"] = len(ops)
        for op in ops:
            if op.get("status") not in OPEN_STATUSES:
                continue
            new_status, why = judge(op)
            db.update_file_operation(conn, op["id"], status=new_status,
                                     error_message=f"启动对账：{why}")
            db.append_activity(conn, "warn" if new_status == NEEDS_RECOVERY else "info",
                               "fileop_reconcile",
                               f"{new_status}：{Path(str(op.get('target_path') or '')).name} — {why}",
                               object_type="file_operation", object_id=op["id"])
            item = {**op, "status": new_status, "reason": why}
            if new_status == NEEDS_RECOVERY:
                out["recovered"].append(item)
            else:
                out["resolved_by_disk"].append(item)
    finally:
        conn.close()
    return out


def pending_recovery(db_path=None) -> list[dict]:
    """界面上"需要人工处理"的那批（只读，不改状态）。"""
    conn = db.open_db(db_path)
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM file_operation WHERE status=? ORDER BY created_at DESC",
            (NEEDS_RECOVERY,))]
    finally:
        conn.close()
