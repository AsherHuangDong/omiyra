# -*- coding: utf-8 -*-
"""活动流导出（v1.6 · 活动日志筛选之后的一步）。

为什么单独一个模块：导出是纯函数（给定行 → 文本），界面只负责选路径和写盘。
导出格式刻意选纯文本：出问题时要能直接贴进对话/issue，不需要任何阅读器。

不做"自动上传"——本地优先是这个项目的前提。
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path
from typing import Iterable

HEADER = ("时间", "级别", "类型", "对象", "内容")


def to_text(rows: Iterable[dict], title: str = "") -> str:
    """把活动行渲染成带表头的纯文本（列对齐靠 CSV 引号保证可读，不做花活）。"""
    buf = io.StringIO()
    buf.write(title or f"己间 OMIYRA · 活动日志导出 {datetime.now():%Y-%m-%d %H:%M:%S}")
    buf.write("\n")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(HEADER)
    n = 0
    for row in rows:
        obj = str(row.get("object_type") or "")
        oid = str(row.get("object_id") or "")
        writer.writerow((
            row.get("created_at") or "",
            row.get("level") or "",
            row.get("event_type") or "",
            f"{obj}:{oid}" if obj else (oid or ""),
            (row.get("message") or "").replace("\n", " "),
        ))
        n += 1
    buf.write(f"\n共 {n} 条\n")
    return buf.getvalue()


def export_text(rows: Iterable[dict], path, title: str = "") -> dict:
    """写到指定文件（UTF-8 带 BOM，Excel 双击打开不乱码）。返回 {"path", "count", "bytes"}。"""
    rows = list(rows)
    text = to_text(rows, title)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8-sig")
    return {"path": str(target), "count": len(rows), "bytes": target.stat().st_size}


def default_name(prefix: str = "activity") -> str:
    return f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}.txt"
