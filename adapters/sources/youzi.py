# -*- coding: utf-8 -*-
"""聚合影库（柚子 / 野果）适配器。

两个站的解析器是同一个（`updater_core.check_catalog` 读全部候选源取集数最全的那个），
所以这里只按域名区分 adapter_id，检查逻辑交给已验证的引擎函数，一行不改。
"""
from __future__ import annotations

from typing import Any

from .base import DiscoveredItem, SourceAdapter, fingerprint_of


def _core():
    import updater_core

    return updater_core


class _CatalogAdapter(SourceAdapter):
    """聚合影库系（youzidj.com / yeguodj.com）的共同实现。"""

    adapter_id = ""
    display_name = ""
    domains: tuple[str, ...] = ()
    catalog_source_id = ""

    def capabilities(self) -> dict:
        return {
            # smart_search 实测按 page=1..3 翻，页数由站内分页决定
            "supports_pagination": True,
            # 每次都是整篇重读，没有游标，别假装能增量
            "supports_incremental": False,
            # 站内没有稳定的条目 id，只有剧集页 URL；URL 变了就认不出是同一部
            "supports_stable_item_id": False,
            # 能看到分季、每集时长与锁定状态
            "supports_item_detail": True,
            # m3u8 分片直链可以取
            "supports_direct_download": True,
            # 浏览与下载都不需要账号
            "requires_authentication": False,
            # HLS AES-128 解密链路未做过端到端验证，一律 False
            "supports_encrypted_stream": False,
            "rate_limit_notes": "翻页 1–3 页足够；抓太快会超时，未见明确限速",
        }

    def validate_config(self, config: dict) -> list[str]:
        if not isinstance(config, dict):
            return ["配置必须是键值对象"]
        url = str(config.get("url") or "").strip()
        query = str(config.get("query") or "").strip()
        problems: list[str] = []
        if not url and not query:
            problems.append("要填剧集页链接或剧名（二选一）")
        if url:
            sid = _core().source_id_of_url(url)
            if sid != self.catalog_source_id:
                want = "、".join(self.domains)
                problems.append(f"这个链接不是{self.display_name}的（域名要含 {want}）")
        return problems

    def check_source(self, item: dict, cfg: dict, log: Any = None) -> Any:
        say = log or (lambda _m: None)
        return _core().check_catalog(item or {}, cfg, say)

    def fetch_items(self, config: dict, cfg: dict, cursor: Any = None,
                    log: Any = None) -> dict:
        say = log or (lambda _m: None)
        out: dict = {"items": [], "cursor": None, "notes": []}
        query = str((config or {}).get("query") or "").strip()
        if not query:
            out["notes"].append("先填剧名")
            return out
        # 只搜聚合影库，不越界去 Telegram 兜底（兜底是 auto 模式的事）
        res = _core().smart_search(query, cfg, say, mode="juhe")
        for cand in res.get("candidates") or []:
            if cand.get("kind") != "youzi" or cand.get("source") != self.catalog_source_id:
                continue
            title = str(cand.get("title") or "").strip()
            url = str(cand.get("url") or "").strip()
            out["items"].append(DiscoveredItem(
                source_id=self.adapter_id,
                title=title,
                item_uri=url,
                media_type="video",
                fingerprint=fingerprint_of(self.adapter_id, url or title),
                metadata={"score": cand.get("score"), "source_label": cand.get("source_label"),
                          "from": "smart_search:juhe"},
            ))
        out["notes"].extend(res.get("notes") or [])
        return out

    def to_discovered(self, item: dict, result: Any) -> list[DiscoveredItem]:
        item = item or {}
        title = str(getattr(result, "title", "") or item.get("name") or "").strip()
        url = str(getattr(result, "source_url", "") or item.get("url") or "").strip()
        meta = {
            "latest": int(getattr(result, "latest", 0) or 0),
            "episode_count": len(getattr(result, "episodes", None) or []),
            "checked_from": "check_catalog",
        }
        if getattr(result, "error", ""):
            meta["error"] = str(result.error)
        if getattr(result, "others", None):
            meta["others"] = result.others
        if getattr(result, "source_title", ""):
            meta["source_title"] = str(result.source_title)
        return [DiscoveredItem(
            source_id=self.adapter_id,
            title=title,
            item_uri=url,
            media_type="video",
            fingerprint=fingerprint_of(self.adapter_id, url or title),
            metadata=meta,
        )]


class YouziAdapter(_CatalogAdapter):
    adapter_id = "youzi"
    display_name = "柚子短剧"
    domains = ("youzidj.com",)
    catalog_source_id = "youzi"


class YeguoAdapter(_CatalogAdapter):
    adapter_id = "yeguo"
    display_name = "野果短剧"
    domains = ("yeguodj.com",)
    catalog_source_id = "yeguo"
