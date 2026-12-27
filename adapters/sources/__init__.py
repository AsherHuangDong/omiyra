# -*- coding: utf-8 -*-
"""适配器注册表 + 内置来源落库。

`source` 表里的内置来源 id 直接用 adapter_id（youzi / yeguo / telegram），
用户自建的来源用 `adapters.ids.source_row_id()` 派生，避免和内置撞号。
"""
from __future__ import annotations

import json
from typing import Iterable, Optional

from .base import (CAPABILITY_KEYS, EXTRA_CAPABILITY_KEYS, DiscoveredItem,
                   SourceAdapter, check_capabilities)
from .telegram import TelegramAdapter
from .youzi import YeguoAdapter, YouziAdapter

_ADAPTERS: dict[str, SourceAdapter] = {
    a.adapter_id: a for a in (YouziAdapter(), YeguoAdapter(), TelegramAdapter())
}

# 内置来源：这三条永远存在于 source 表，用户可以停用但不能删
BUILTIN_SOURCE_IDS = ("youzi", "yeguo", "telegram")

__all__ = [
    "CAPABILITY_KEYS", "EXTRA_CAPABILITY_KEYS", "DiscoveredItem", "SourceAdapter",
    "check_capabilities", "get_adapter", "list_adapters", "ensure_builtin_sources",
    "BUILTIN_SOURCE_IDS",
]


def get_adapter(adapter_id: str) -> Optional[SourceAdapter]:
    return _ADAPTERS.get(str(adapter_id or "").strip())


def list_adapters() -> list[SourceAdapter]:
    return list(_ADAPTERS.values())


def _builtin_config(adapter: SourceAdapter) -> dict:
    if adapter.adapter_id == "telegram":
        return {"chat": ""}
    return {"url": "", "query": ""}


def ensure_builtin_sources(conn) -> int:
    """把三个内置来源补进 `source` 表（幂等，不覆盖用户改过的启停与配置）。"""
    from storage import database as db

    added = 0
    for adapter_id in BUILTIN_SOURCE_IDS:
        adapter = _ADAPTERS[adapter_id]
        if db.get_source(conn, adapter_id):
            continue
        db.upsert_source(conn, {
            "id": adapter_id,
            "adapter_id": adapter.adapter_id,
            "name": adapter.display_name,
            "config_json": json.dumps(_builtin_config(adapter), ensure_ascii=False),
            "enabled": True,
            "status": "unknown",
            "meta_json": json.dumps({"builtin": True, "capabilities": adapter.capabilities()},
                                    ensure_ascii=False),
        })
        added += 1
    return added


def source_config(source_row: dict) -> dict:
    """读 source 行的 config_json，坏 JSON 当空配置（不抛异常）。"""
    raw = (source_row or {}).get("config_json")
    if not raw:
        return {}
    try:
        got = json.loads(raw)
        return got if isinstance(got, dict) else {}
    except (TypeError, ValueError):
        return {}


def describe_sources(conn) -> list[dict]:
    """界面用：来源行 + 适配器能力 + 配置解析结果，一次给全。"""
    from storage import database as db

    out = []
    for row in db.list_sources(conn):
        adapter = get_adapter(row.get("adapter_id"))
        caps = adapter.capabilities() if adapter else {}
        out.append({
            **row,
            "display_name": adapter.display_name if adapter else row.get("adapter_id"),
            "capabilities": caps,
            "capabilities_text": adapter.describe_capabilities() if adapter else "未知适配器",
            "capabilities_short": adapter.describe_capabilities(short=True) if adapter else "未知适配器",
            "capability_problems": check_capabilities(caps) if adapter else ["未知适配器"],
            "config": source_config(row),
        })
    return out
