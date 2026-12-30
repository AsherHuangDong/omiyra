# -*- coding: utf-8 -*-
"""失败说明与异常 → 用户能懂的一类 + 下一步该干什么。

为什么单独一层：引擎里失败的形态是「一句技术串」（`HTTP 404`、`database is locked`、
`目标磁盘空间不足…`），界面过去只会把它当一行备注显示，用户看到的是一个"失败"
两个字的结论。这里把四类最常撞上的问题（片源失效 / 磁盘写满 / 库被占用 / 体检异常）
认出来，给一句人话标题、一句原因、一句去处，界面拿它拼「详情 / 日志」对话框。

只做分类，不改任何数据；认不出来的一律 `unknown`，原文照旧带出去（证据不丢）。
"""
from __future__ import annotations

import re

SCHEMA = 1

# kind -> (标题, 一句话原因, 下一步)
KINDS: dict[str, tuple[str, str, str]] = {
    "precheck": (
        "体检异常",
        "库体检发现硬性问题（账本与磁盘对不上、成片失联或没人认领的成片）。",
        "总览页「体检异常」或本对话框的详情里看分类清单；完整报告在 logs\\library-audit-*.md。",
    ),
    "source_dead": (
        "片源失效",
        "片源站没给出可用的剧集数据：地址改版、返回错误、或 Telegram 频道认不出来。",
        "去「来源」页看这条来源最近一次检查的结论；Telegram 条目先在清单里补上频道再试。",
    ),
    "disk_full": (
        "磁盘写满",
        "目标磁盘没有足够空间把这一集写完（系统报空间不足）。",
        "清出空间或把条目的输出目录改到别的盘；旧成片不会被覆盖，补齐后可重跑。",
    ),
    "db_locked": (
        "库被占用",
        "索引库被另一个进程锁住，写入在超时时间内没等到锁。",
        "等当前任务结束、或关掉另一个 OMIYRA 窗口后重试；已下载的文件都还在。",
    ),
    "cancelled": (
        "已取消",
        "这一轮被手动停止（下载进程已结束，半截文件已清）。",
        "重新点「开始追更」会继续补做，已完成的集不会重下。",
    ),
    "unknown": (
        "失败",
        "没有归类的失败，原文见下方。",
        "复制这段详情，或打开当日日志看上下文。",
    ),
}

# 顺序有讲究：磁盘/库/体检这类"环境问题"先认，避免被泛化的 "失败" 抢走
_RULES: list[tuple[str, str]] = [
    ("disk_full", r"空间不足|磁盘已满|磁盘满|no space left|errno\s*28|winerror\s*112|"
                  r"not enough space|disk full"),
    ("db_locked", r"database is locked|database table is locked|库被占用|database is busy|"
                  r"sqlite_busy|locked"),
    ("precheck", r"体检异常|硬性问题|没人认领|成片失联"),
    ("cancelled", r"已取消|被手动停止|stop_requested|taskkill"),
    ("source_dead", r"没填频道|认不出|解析不到|获取失败|请求失败|http\s*\d{3}|状态码|"
                    r"连接超时|timed out|timeout|connection|404|403|502|503|ssl|"
                    r"没有返回|空结果|频道搜索失败|剧集页"),
]


def classify(text: object) -> dict[str, str]:
    """把一句失败说明/异常归到某一类，返回值可直接喂给界面。"""
    raw = str(text or "").strip()
    kind = "unknown"
    for name, pattern in _RULES:
        if re.search(pattern, raw, re.IGNORECASE):
            kind = name
            break
    title, reason, hint = KINDS[kind]
    return {"kind": kind, "title": title, "reason": reason, "hint": hint, "raw": raw}


def explain(text: object) -> str:
    """给列表/页脚用的一行：`片源失效 · 原文`（认不出就只回原文）。"""
    info = classify(text)
    raw = info["raw"]
    if not raw:
        return ""
    if info["kind"] == "unknown":
        return raw
    return f"{info['title']} · {raw}"


def from_exception(exc: BaseException) -> dict[str, str]:
    """异常对象 → 同一套分类（下载/合并里抛上来的 OSError / RuntimeError 都走这里）。"""
    text = f"{type(exc).__name__}: {exc}"
    errno = getattr(exc, "errno", None)
    winerror = getattr(exc, "winerror", None)
    if errno == 28 or winerror == 112:
        text += " [errno 28 / winerror 112：磁盘空间不足]"
    info = classify(text)
    info["raw"] = str(exc)
    return info
