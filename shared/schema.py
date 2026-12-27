# -*- coding: utf-8 -*-
"""跨进程数据契约（Phase 1 / T1.4）。

GUI 与 Engine 是两个进程，靠 progress.json 通信。现状没有版本号：
引擎改字段、界面还是老的，就会出现"界面一行不报、但一直是空白"这种静默错误。

本模块只加两样东西：
1. PROGRESS_SCHEMA_VERSION 常量（写进 progress.json）；
2. validate_progress()，读侧用它判断"能不能按当前版本解释这份数据"。

不改任何既有字段的语义。
"""
from __future__ import annotations

PROGRESS_SCHEMA_VERSION = 1

# 缺任何一个，界面就无法可靠显示进度
PROGRESS_REQUIRED_FIELDS: tuple[str, ...] = (
    "schema_version",
    "mode",
    "total",
    "done",
    "finished",
    "items",
)


def validate_progress(data) -> tuple[bool, str]:
    """校验一份 progress 数据。

    返回 (ok, reason)：
    - (True, "")               可以按当前版本使用
    - (False, "不是字典")       数据本身坏了
    - (False, "版本 99 > 1")    引擎比界面新，界面不该硬解释
    - (False, "缺字段：xxx")    引擎比界面旧，或写入被截断
    """
    if not isinstance(data, dict) or not data:
        return False, "进度数据为空或格式不对"

    version = data.get("schema_version")
    if version is None:
        # 兼容 Phase 1 之前写下的旧进度文件：缺 schema_version 但字段齐全时按 v1 读，
        # 只是提示一次，不阻断显示（否则升级后第一次打开会一片空白）。
        missing = [f for f in PROGRESS_REQUIRED_FIELDS if f != "schema_version" and f not in data]
        if missing:
            return False, "缺字段：" + "、".join(missing[:3])
        return True, ""

    try:
        version = int(version)
    except (TypeError, ValueError):
        return False, f"版本号不是整数：{version!r}"

    if version > PROGRESS_SCHEMA_VERSION:
        return False, f"进度版本 v{version} 比程序支持的 v{PROGRESS_SCHEMA_VERSION} 新"

    missing = [f for f in PROGRESS_REQUIRED_FIELDS if f not in data]
    if missing:
        return False, "缺字段：" + "、".join(missing[:3])
    return True, ""
