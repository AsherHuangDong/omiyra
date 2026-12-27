# -*- coding: utf-8 -*-
"""域层：任务状态机（P4）。

只放"什么是合法状态、什么转换被允许"这类纯规则，不碰数据库、不碰 GUI、不碰文件。
`storage/database.py` 负责怎么存，`engine/tasks.py` 负责什么时候写。

一条硬约束（来自 docs/03 §9 与 P4 计划的裁决）：
**只允许执行器真实支持的状态转换**。当前下载执行器（HLS/tdl）不支持暂停/恢复，
所以 `PAUSING` / `PAUSED` 状态常量保留（对齐规范、将来接别的执行器用），
但不在 `SUPPORTED_STATUSES` 里，也不要出现在界面上——不显示假按钮。
"""
from __future__ import annotations

from typing import Iterable

# ---- 规范里的 12 态（docs/03 §9）-----------------------------------------
PENDING = "PENDING"
PREPARING = "PREPARING"
DOWNLOADING = "DOWNLOADING"
PAUSING = "PAUSING"
PAUSED = "PAUSED"
VERIFYING = "VERIFYING"
ORGANIZING = "ORGANIZING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
RETRY_WAIT = "RETRY_WAIT"
CANCELLED = "CANCELLED"
NEEDS_ATTENTION = "NEEDS_ATTENTION"

ALL_STATUSES = (PENDING, PREPARING, DOWNLOADING, PAUSING, PAUSED, VERIFYING,
                ORGANIZING, COMPLETED, FAILED, RETRY_WAIT, CANCELLED, NEEDS_ATTENTION)

# 本项目的执行器真正支持的状态
SUPPORTED_STATUSES = (PENDING, PREPARING, DOWNLOADING, VERIFYING, ORGANIZING,
                      COMPLETED, FAILED, RETRY_WAIT, CANCELLED, NEEDS_ATTENTION)

# 终态：不会再自己往前走。FAILED 也算"结束了"，但它允许被重试（回 PENDING），
# 这一点和 COMPLETED / CANCELLED 的"死胡同"不同，所以 A3 单独断言。
TERMINAL_STATUSES = (COMPLETED, FAILED, CANCELLED)

STATUS_LABELS = {
    PENDING: "待执行",
    PREPARING: "准备中",
    DOWNLOADING: "抓取中",
    PAUSING: "暂停中",
    PAUSED: "已暂停",
    VERIFYING: "校验中",
    ORGANIZING: "整理中",
    COMPLETED: "已完成",
    FAILED: "失败",
    RETRY_WAIT: "等待重试",
    CANCELLED: "已取消",
    NEEDS_ATTENTION: "需要人工处理",
}

# 允许的转换：起点 → 可去的下一站
TRANSITIONS: dict[str, tuple[str, ...]] = {
    PENDING: (PREPARING, CANCELLED, FAILED, RETRY_WAIT),
    # PREPARING 能直接 COMPLETED：只检查/已是最新这类任务在编译期就到头了，没有下载环节
    PREPARING: (DOWNLOADING, COMPLETED, FAILED, CANCELLED, NEEDS_ATTENTION),
    DOWNLOADING: (VERIFYING, FAILED, CANCELLED),
    VERIFYING: (ORGANIZING, FAILED, NEEDS_ATTENTION, CANCELLED),
    ORGANIZING: (COMPLETED, FAILED, NEEDS_ATTENTION),
    RETRY_WAIT: (PENDING, CANCELLED, FAILED),
    # 失败可以重试（回 PENDING），也可以被人工标记完成/放弃
    FAILED: (PENDING, CANCELLED, NEEDS_ATTENTION),
    NEEDS_ATTENTION: (PENDING, FAILED, CANCELLED),
    # 终态：只有"重开"这一条（PENDING 由新任务承载，不复用 id）
    COMPLETED: (),
    CANCELLED: (),
    # 执行器不支持，故意不给任何出边
    PAUSING: (),
    PAUSED: (),
}


class InvalidTransition(Exception):
    """非法状态转换。带上起点与终点，方便日志与测试断言。"""

    def __init__(self, old: str, new: str) -> None:
        super().__init__(f"任务状态不能从 {old} 变成 {new}")
        self.old = old
        self.new = new


def check_status(status: str) -> str:
    if status not in ALL_STATUSES:
        raise ValueError(f"未知任务状态：{status}")
    return status


def is_supported(status: str) -> bool:
    return status in SUPPORTED_STATUSES


def is_terminal(status: str) -> bool:
    return status in TERMINAL_STATUSES


def next_statuses(status: str) -> tuple[str, ...]:
    return TRANSITIONS.get(status, ())


def can_transition(old: str, new: str) -> bool:
    """同一状态不算转换（幂等写不算错，直接放行给调用方决定是否落事件）。"""
    if old == new:
        return True
    return new in next_statuses(old)


def ensure_transition(old: str, new: str) -> None:
    check_status(old)
    check_status(new)
    if not can_transition(old, new):
        raise InvalidTransition(old, new)


def label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def describe_transitions(status: str) -> str:
    """给界面的中文说明：这个状态还能去哪。"""
    nxt = [label(s) for s in next_statuses(status)]
    return "、".join(nxt) if nxt else "终点状态，不会再变"


def open_statuses() -> Iterable[str]:
    """还没收尾的状态——启动对账要扫这一批。"""
    return [s for s in ALL_STATUSES if s not in TERMINAL_STATUSES]
