# -*- coding: utf-8 -*-
"""文件操作的人工收尾（v1.6 · 补 NEEDS_RECOVERY 的"一键处理"入口）。

为什么还要这一层：`engine/fileops.judge()` 只认它能确定的那一种情形——临时文件已消失
且目标文件在，就按"成功替换后的状态"记 COMPLETED；其余全部落到 NEEDS_RECOVERY，等
人在界面上确认。P4 到 P7 只做到"报账"（`gui.show_recovery` 弹一段文字），患者自己
没法把这条记录收掉，于是它会一直挂在任务页上。

本模块只做两件事：
1. `inspect()`：按磁盘实况给出**建议**（新内容的 expected_bytes 能拿到就跟目标大小比，
   比得上就建议"确认完成"，比得上但目标不在就建议"把临时文件放回去"，对不上就建议
   "下轮重做"；判不准就交给人）。
2. `apply()`：执行人明确选的四种动作。四个里只有 `restore_temp` 会动磁盘，而且**只在
   目标不存在时**做 `os.replace(temp, target)`——永远不会覆盖已有文件。

红线：不做自动删除、不做自动覆盖、不因为"看着像成功了"就悄悄改状态。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from storage import database as db

from engine import fileops

ACTIONS = ("confirm_done", "retry", "lost", "restore_temp")

ACTION_LABELS = {
    "confirm_done": "确认完成",
    "retry": "下轮重做",
    "lost": "标为丢失",
    "restore_temp": "把临时文件放回目标",
}

SUGGEST_TEXT = {
    "done": "建议：确认完成",
    "restore": "建议：把临时文件放回目标",
    "retry": "建议：下轮重做",
    "lost": "建议：标为丢失",
    "manual": "需要人工判断",
}


def _size(path: Optional[str]) -> int:
    """文件字节数；取不到返回 -1（不是 0，0 是"空文件"这个真实存在的情况）。"""
    if not path:
        return -1
    try:
        return Path(str(path)).stat().st_size
    except OSError:
        return -1


def _same_path(a: Optional[str], b: Optional[str]) -> bool:
    if not a or not b:
        return False
    try:
        return os.path.normcase(os.path.abspath(str(a))) == \
            os.path.normcase(os.path.abspath(str(b)))
    except OSError:
        return False


def inspect(op: dict) -> dict:
    """只读：这条记录现在在盘上是什么情况，以及最可能该怎么收尾。"""
    target = op.get("target_path")
    temp = op.get("temp_path") or op.get("source_path")
    temp_real = "" if _same_path(temp, target) else (temp or "")
    t_size = _size(target)
    p_size = _size(temp_real)
    expected = op.get("expected_bytes")
    try:
        expected = int(expected) if expected is not None else 0
    except (TypeError, ValueError):
        expected = 0

    target_exists = t_size >= 0
    temp_exists = p_size >= 0

    suggest, why = "manual", ""
    if target_exists and expected and t_size == expected:
        suggest, why = "done", f"目标文件 {t_size} B 与新内容预期大小一致"
    elif target_exists and not expected:
        suggest, why = "manual", "记录里没有预期大小，只能由你确认目标是不是新内容"
    elif target_exists and expected and t_size != expected:
        suggest, why = "retry", f"目标 {t_size} B ≠ 新内容 {expected} B，多半还是旧片"
    elif not target_exists and temp_exists and (not expected or p_size == expected):
        suggest, why = "restore", f"目标不在，临时文件 {p_size} B 完整，可放回目标"
    elif not target_exists and temp_exists:
        suggest, why = "manual", f"临时文件 {p_size} B ≠ 新内容 {expected} B，放回去也不对"
    elif not target_exists and not temp_exists:
        suggest, why = "lost", "目标与临时文件都不在了"

    can_restore = (not target_exists) and temp_exists and (not expected or p_size == expected)
    return {
        "target_exists": target_exists,
        "temp_exists": temp_exists,
        "target_size": t_size,
        "temp_size": p_size,
        "expected_bytes": expected,
        "suggest": suggest,
        "why": why,
        "can_restore": can_restore,
    }


def apply(db_path=None, op: Optional[dict] = None, action: str = "",
          note: str = "") -> dict:
    """执行人选的收尾动作。返回 {"ok", "status", "message"}，失败不改任何东西。"""
    if not op:
        return {"ok": False, "status": "", "message": "没有选中记录"}
    if action not in ACTIONS:
        return {"ok": False, "status": "", "message": f"不认识的动作：{action}"}

    info = inspect(op)
    target = str(op.get("target_path") or "")
    temp = str(op.get("temp_path") or op.get("source_path") or "")
    name = Path(target or temp or "（无路径）").name

    if action == "restore_temp":
        if not info["can_restore"]:
            return {"ok": False, "status": "", "message": "按当前磁盘状态不能放回（目标已存在或临时文件不完整）"}
        try:
            os.replace(temp, target)
        except OSError as exc:
            return {"ok": False, "status": "", "message": f"放回失败：{exc}"}
        status, msg = fileops.COMPLETED, f"已把临时文件放回目标：{name}"
    elif action == "confirm_done":
        if not info["target_exists"]:
            return {"ok": False, "status": "", "message": "目标文件不在，不能确认完成"}
        status, msg = fileops.COMPLETED, f"人工确认完成：{name}"
    elif action == "retry":
        status, msg = fileops.FAILED, f"人工判定下轮重做：{name}"
    else:  # lost
        status, msg = fileops.FAILED, f"人工判定已丢失、需要重新追更：{name}"

    detail = f"{msg}（{info['why']}）" + (f"；备注：{note}" if note else "")
    conn = db.open_db(db_path)
    try:
        db.update_file_operation(conn, str(op.get("id") or ""), status=status,
                                 error_message=detail)
        db.append_activity(conn, "info" if status == fileops.COMPLETED else "warn",
                           "fileop_recourse", detail,
                           object_type="file_operation", object_id=str(op.get("id") or ""))
    finally:
        conn.close()
    return {"ok": True, "status": status, "message": detail}


def auto_resolve(db_path=None) -> dict:
    """一键：只收掉"建议确认完成"的那批，其余原样留给人。

    做的是纯写库动作，不动任何文件；返回 {"done": n, "left": [...]}，
    left 里每条带 inspect 的结果，界面直接铺出来。
    """
    conn = db.open_db(db_path)
    try:
        ops = [dict(r) for r in conn.execute(
            "SELECT * FROM file_operation WHERE status=? ORDER BY created_at",
            (fileops.NEEDS_RECOVERY,))]
        done = 0
        left: list[dict] = []
        for op in ops:
            info = inspect(op)
            if info["suggest"] == "done":
                detail = f"一键落定：{Path(str(op.get('target_path') or '')).name}（{info['why']}）"
                db.update_file_operation(conn, op["id"], status=fileops.COMPLETED,
                                         error_message=detail)
                db.append_activity(conn, "info", "fileop_auto_resolve", detail,
                                   object_type="file_operation", object_id=op["id"])
                done += 1
            else:
                left.append({**op, **info})
        return {"done": done, "left": left}
    finally:
        conn.close()


def listing(db_path=None) -> list[dict]:
    """待处理清单 + 每条的建议（界面用，只读）。"""
    conn = db.open_db(db_path)
    try:
        ops = [dict(r) for r in conn.execute(
            "SELECT * FROM file_operation WHERE status=? ORDER BY created_at DESC",
            (fileops.NEEDS_RECOVERY,))]
    finally:
        conn.close()
    return [{**op, **inspect(op)} for op in ops]
