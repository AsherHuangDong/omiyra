# -*- coding: utf-8 -*-
"""任务记录器（P4）。

定位：**在现有 `run_all` / `run_item` 外面套一层"虚拟任务"**，不改内层业务逻辑。
一轮运行 = 一个 `run` 任务；每部剧 = 一个子任务；关键阶段写 `task_event`。

三条硬约束：
1. 记录失败绝不能影响追更本身——所有写库都过 `_guard`，出错只累加 `errors` 并往文本日志吐一行。
2. 状态变化必须过 `domain/task.py` 的状态机；非法转换不阻断业务，但要留下 `status_violation`
   事件，方便事后审计（"为什么界面显示成这个状态"能查到）。
3. 录制器是**进程级单例**，多线程共用一个连接 + 一把锁（`check_same_thread=False`）。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Callable, Optional

from domain import task as T
from storage import database as db

_LOCK = threading.RLock()
_SEQ = 0
_SEQ_LOCK = threading.Lock()
_ACTIVE: Optional["TaskRecorder"] = None


def _new_id(prefix: str) -> str:
    """任务 id：时间 + 进程内自增。不用 uuid——日志里要能一眼看出先后。"""
    import time

    global _SEQ
    with _SEQ_LOCK:
        _SEQ += 1
        n = _SEQ
    return f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}-{n:04d}"


class TaskRecorder:
    """把一次运行的阶段写进 `task` / `task_event` / `activity_log`。"""

    def __init__(self, path=None, max_retries: int = 3,
                 sink: Optional[Callable[[str], None]] = None) -> None:
        self._path = path
        self.max_retries = int(max_retries or 3)
        self.sink = sink
        self.errors = 0
        self._conn = None
        self._conn_lock = threading.RLock()
        # item id → 任务号。run_item 深处拿不到 task_id，靠这张表找回来。
        self._item_tasks: dict[str, str] = {}

    # ------------------------------------------------------------------ 连接
    def _db(self):
        if self._conn is not None:
            return self._conn
        with self._conn_lock:
            if self._conn is None:
                conn = db.connect(self._path, same_thread_only=False)
                db.init_db(conn)
                self._conn = conn
        return self._conn

    def close(self) -> None:
        with self._conn_lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:  # noqa: BLE001
                    pass
                self._conn = None

    def _complain(self, what: str, exc: BaseException) -> None:
        self.errors += 1
        if self.sink:
            try:
                self.sink(f"  ⚠ 任务记录失败（{what}）：{exc}")
            except Exception:  # noqa: BLE001
                pass

    def _guard(self, what: str, fn: Callable[[], Any], default=None):
        """所有写库的唯一入口：失败只记一笔，绝不向业务抛。"""
        try:
            with self._conn_lock:
                return fn()
        except Exception as exc:  # noqa: BLE001
            self._complain(what, exc)
            return default

    # ------------------------------------------------------------------ 创建
    def create_run(self, title: str, mode: str = "run", total: int = 0,
                   parent_id: Optional[str] = None) -> Optional[str]:
        task_id = _new_id("run")
        row = {
            "id": task_id, "task_type": "run", "parent_id": parent_id, "title": title,
            "status": T.PENDING, "status_note": f"模式 {mode}，共 {total} 条",
            "max_retries": self.max_retries,
            "started_at": db.now_text(),
        }
        self._guard("create_run", lambda: db.insert_task(self._db(), row))
        self.event(task_id, "run_created", f"{title}：{total} 条待处理")
        return task_id

    def create_item(self, run_id: Optional[str], item: dict,
                    status: str = T.PENDING) -> Optional[str]:
        task_id = _new_id("item")
        row = {
            "id": task_id, "task_type": "item", "parent_id": run_id,
            "item_id": item.get("id"), "title": str(item.get("name") or "未命名"),
            "status": status, "source_id": item.get("source_id"),
            "max_retries": self.max_retries,
            "target_path": item.get("merged_file"),
            "started_at": db.now_text(),
        }
        self._guard("create_item", lambda: db.insert_task(self._db(), row))
        with _LOCK:
            if item.get("id"):
                self._item_tasks[str(item["id"])] = task_id
        self.event(task_id, "item_created", f"开始处理「{row['title']}」")
        return task_id

    def task_of(self, item_id: Optional[str]) -> Optional[str]:
        """按业务条目 id 找回这次的任务号（run_item 深处用）。"""
        if not item_id:
            return None
        with _LOCK:
            return self._item_tasks.get(str(item_id))

    def forget(self, item_id: Optional[str]) -> None:
        with _LOCK:
            self._item_tasks.pop(str(item_id or ""), None)

    # ------------------------------------------------------------------ 写事件
    def event(self, task_id: Optional[str], event_type: str, message: str = "",
              details: Optional[dict] = None) -> None:
        if not task_id:
            return
        self._guard("event", lambda: db.append_task_event(
            self._db(), task_id, event_type, message, details=details))

    def step(self, task_id: Optional[str], status: str, event_type: str = "",
             message: str = "", details: Optional[dict] = None,
             **fields: Any) -> None:
        """换状态 + 写事件。非法转换留痕但不阻断。"""
        if not task_id:
            return

        def _run() -> None:
            conn = self._db()
            row = db.get_task(conn, task_id)
            if row is None:
                return
            old = str(row.get("status") or T.PENDING)
            if not T.can_transition(old, status):
                db.append_task_event(
                    conn, task_id, "status_violation",
                    f"非法转换 {old} → {status}（已按真实结果写入，请检查调用方）",
                    old_status=old, new_status=old)
                db.append_activity(conn, "warn", "status_violation",
                                   f"{row.get('title')}：{old} → {status} 不被状态机允许",
                                   object_type="task", object_id=task_id)
            patch: dict[str, Any] = {"status": status}
            if message:
                patch["status_note"] = message
            if status == T.COMPLETED:
                patch["completed_at"] = db.now_text()
                patch["progress"] = 1.0
            patch.update({k: v for k, v in fields.items() if v is not None})
            db.update_task(conn, task_id, **patch)
            db.append_task_event(conn, task_id, event_type or "status_change", message,
                                 old_status=old, new_status=status, details=details)

        self._guard("step", _run)

    def fail(self, task_id: Optional[str], code: str, message: str,
             needs_attention: bool = False) -> None:
        self.step(task_id, T.NEEDS_ATTENTION if needs_attention else T.FAILED,
                  "failed", message, error_code=code, error_message=message[:1000])

    def finish(self, task_id: Optional[str], message: str = "",
               status: str = T.COMPLETED) -> None:
        self.step(task_id, status, "finished", message)

    def progress(self, task_id: Optional[str], fraction: float, note: str = "") -> None:
        if not task_id:
            return
        value = max(0.0, min(1.0, float(fraction or 0.0)))
        self._guard("progress", lambda: db.update_task(self._db(), task_id, progress=value))

    def request_cancel(self, task_id: Optional[str], reason: str = "") -> None:
        if not task_id:
            return
        self._guard("request_cancel", lambda: db.request_task_cancel(self._db(), task_id))
        self.event(task_id, "cancel_requested", reason or "用户请求取消")

    def cancel_requested(self, task_id: Optional[str]) -> bool:
        if not task_id:
            return False
        got = self._guard("cancel_requested",
                          lambda: db.cancel_requested(self._db(), task_id), default=False)
        return bool(got)

    # ------------------------------------------------------------------ 文件操作
    def begin_fileop(self, task_id: Optional[str], operation_type: str,
                     source_path: str, target_path: str, temp_path: str = "",
                     expected_bytes: Optional[int] = None) -> Optional[str]:
        op_id = self._guard("begin_fileop", lambda: db.insert_file_operation(self._db(), {
            "id": _new_id("op"),
            "task_id": task_id, "operation_type": operation_type,
            "source_path": str(source_path or ""), "target_path": str(target_path or ""),
            "temp_path": str(temp_path or ""), "status": "IN_PROGRESS",
            "expected_bytes": expected_bytes,
        }))
        return op_id

    def update_fileop(self, op_id: Optional[str], status: str, **fields: Any) -> None:
        if not op_id:
            return
        patch = {"status": status}
        patch.update({k: v for k, v in fields.items() if v is not None})
        self._guard("update_fileop",
                    lambda: db.update_file_operation(self._db(), op_id, **patch))

    def activity(self, level: str, event_type: str, message: str,
                 object_type: Optional[str] = None, object_id: Optional[str] = None,
                 details: Optional[dict] = None) -> None:
        self._guard("activity", lambda: db.append_activity(
            self._db(), level, event_type, message, object_type, object_id, details))

    # ------------------------------------------------------------------ 读
    def open_tasks(self) -> list[dict]:
        return self._guard("open_tasks", lambda: db.open_tasks(self._db()), default=[]) or []

    def events(self, task_id: str) -> list[dict]:
        return self._guard("events",
                           lambda: db.list_task_events(self._db(), task_id), default=[]) or []


# ---------------------------------------------------------------------- 单例
def active() -> Optional[TaskRecorder]:
    """当前运行的录制器。没有就返回 None——所有打点都必须容忍 None。"""
    return _ACTIVE


@contextmanager
def session(recorder: Optional[TaskRecorder]):
    """把录制器挂成当前实例，离开时还原（异常退出也要还原）。"""
    global _ACTIVE
    prev = _ACTIVE
    _ACTIVE = recorder
    try:
        yield recorder
    finally:
        _ACTIVE = prev
