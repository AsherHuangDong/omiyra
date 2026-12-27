# -*- coding: utf-8 -*-
"""Telegram 频道适配器。

包壳 `updater_core.check_telegram` 与 `smart_search(mode="telegram")`。
两处实测限制必须如实声明，否则界面会假装支持它做不到的事：

1. 会话库 `%APPDATA%\\TelegramDownloader\\session\\kv.db` 是 bbolt，**独占**——
   不能多进程并发，只能靠 `tgsearch -batch -jobs` 在进程内并发；
2. 一次翻 1200 条以上会被 Telegram 限速，tdl 闷头等，界面看起来像卡死。
"""
from __future__ import annotations

from typing import Any

from .base import DiscoveredItem, SourceAdapter, fingerprint_of


def _core():
    import updater_core

    return updater_core


class TelegramAdapter(SourceAdapter):
    adapter_id = "telegram"
    display_name = "Telegram 频道"

    def capabilities(self) -> dict:
        return {
            # tgsearch 支持按条数取值、支持命中即停
            "supports_pagination": True,
            # 每次重新搜或重新导出最近 N 条，没有增量游标
            "supports_incremental": False,
            # 消息有 message_id，但"频道里的一部剧"是按剧名聚合出来的，没有稳定 id
            "supports_stable_item_id": False,
            # 能读到集名、文件大小、时长
            "supports_item_detail": True,
            # tdl 可以直接下载文件
            "supports_direct_download": True,
            # 必须已有 tdl 会话（登录过）
            "requires_authentication": True,
            # 加密视频未验证
            "supports_encrypted_stream": False,
            "rate_limit_notes": "会话库 bbolt 独占，不能多进程并发；一次翻 1200 条以上会被限速",
        }

    def validate_config(self, config: dict) -> list[str]:
        if not isinstance(config, dict):
            return ["配置必须是键值对象"]
        chat = str(config.get("chat") or "").strip()
        if not chat:
            return ["要填频道（-100… / @名字 / t.me/xxx）"]
        try:
            ref = _core().normalize_chat_ref(chat)
        except Exception as exc:  # noqa: BLE001 - 归一化失败就是配置错
            return [f"频道写法认不出来：{exc}"]
        if not ref:
            return ["频道写法认不出来（用 -100… / @名字 / t.me/xxx）"]
        return []

    def check_source(self, item: dict, cfg: dict, log: Any = None) -> Any:
        say = log or (lambda _m: None)
        return _core().check_telegram(item or {}, cfg, say)

    def fetch_items(self, config: dict, cfg: dict, cursor: Any = None,
                    log: Any = None) -> dict:
        say = log or (lambda _m: None)
        out: dict = {"items": [], "cursor": None, "notes": []}
        config = config or {}
        query = str(config.get("query") or "").strip()
        chat = str(config.get("chat") or "").strip()
        if not query:
            out["notes"].append("先填剧名")
            return out
        if not chat:
            out["notes"].append("先填频道")
            return out
        res = _core().smart_search(query, cfg, say, mode="telegram", chat=chat)
        for cand in res.get("candidates") or []:
            if cand.get("kind") != "telegram":
                continue
            title = str(cand.get("title") or "").strip()
            uri = str(cand.get("chat_id") or cand.get("chat") or "").strip()
            out["items"].append(DiscoveredItem(
                source_id=self.adapter_id,
                title=title,
                item_uri=uri,
                media_type="video",
                fingerprint=fingerprint_of(self.adapter_id, uri, title),
                metadata={
                    "latest": int(cand.get("latest") or 0),
                    "episode_count": int(cand.get("episodes") or 0),
                    "chat": cand.get("chat"),
                    "chat_title": cand.get("chat_title"),
                    "query": cand.get("query"),
                    "score": cand.get("score"),
                    "from": "smart_search:telegram",
                },
            ))
        out["notes"].extend(res.get("notes") or [])
        return out

    def to_discovered(self, item: dict, result: Any) -> list[DiscoveredItem]:
        item = item or {}
        title = str(getattr(result, "title", "") or item.get("name") or "").strip()
        chat = str(item.get("telegram_chat") or "").strip()
        meta = {
            "latest": int(getattr(result, "latest", 0) or 0),
            "latest_msg": int(getattr(result, "latest_msg", 0) or 0),
            "episode_count": len(getattr(result, "episodes", None) or []),
            "chat": chat,
            "checked_from": "check_telegram",
        }
        if getattr(result, "error", ""):
            meta["error"] = str(result.error)
        if getattr(result, "note", ""):
            meta["note"] = str(result.note)
        return [DiscoveredItem(
            source_id=self.adapter_id,
            title=title,
            item_uri=chat,
            media_type="video",
            fingerprint=fingerprint_of(self.adapter_id, chat, title),
            metadata=meta,
        )]
