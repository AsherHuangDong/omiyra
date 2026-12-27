# -*- coding: utf-8 -*-
"""来源适配器（P3）。

这一层的职责只有一件事：**把平台差异关在这个包里面**。

引擎里已经验证过的检查函数（`updater_core.check_catalog` / `check_telegram` /
`smart_search`）不改一行，适配器只做三件事：

1. 按规范 §4 声明能力（`capabilities`），实测不到的能力一律写 False；
2. 校验来源配置（`validate_config`），把"链接是野果的却挂在柚子源下"这种错挡在前面；
3. 把结果归一化成 `DiscoveredItem`（规范 §3 的字段），缺的字段留空，不编造。

新增平台时按 docs/07 §11 的流程走；没有实测过的平台不许出现在"已支持"里。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# docs/07 §4 的 7 个键：6 个布尔 + 1 个文本
BOOL_CAPABILITY_KEYS = (
    "supports_pagination",
    "supports_incremental",
    "supports_stable_item_id",
    "supports_item_detail",
    "supports_direct_download",
    "requires_authentication",
)
CAPABILITY_KEYS = BOOL_CAPABILITY_KEYS + ("rate_limit_notes",)

# 规范之外的扩展键：加密流能力。规划里要求"加密源能力标 False 直至验证"，
# 而 §4 的键表里没有对应项，所以单独一个键，默认 False。
EXTRA_CAPABILITY_KEYS = ("supports_encrypted_stream",)

CAPABILITY_LABELS = {
    "supports_pagination": "支持分页",
    "supports_incremental": "支持增量",
    "supports_stable_item_id": "条目有稳定 ID",
    "supports_item_detail": "能读详情",
    "supports_direct_download": "支持直链下载",
    "requires_authentication": "需要登录态",
    "supports_encrypted_stream": "支持加密流",
    "rate_limit_notes": "频率限制",
}


def fingerprint_of(*parts: Any) -> str:
    """没有稳定 id 时用它兜底：同内容算出同一个值，重复发现不会变成两条。"""
    import hashlib

    text = "\x1f".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


@dataclass
class DiscoveredItem:
    """规范 §3 的标准内容对象。所有字段必须来自实际数据或明确推导。"""

    source_id: str
    title: str
    source_item_id: str = ""
    item_uri: str = ""
    published_at: str = ""
    filename: str = ""
    size_bytes: Optional[int] = None
    media_type: str = ""
    metadata: dict = field(default_factory=dict)
    fingerprint: str = ""

    def stable_key(self) -> str:
        """唯一键：来源自己给了稳定 id 就用它，否则用指纹。

        计划 T3.6 明确"无稳定 id 时用指纹"，所以这里不是降级方案，是设计。
        指纹优先锚在 URI 上：实测里同一部剧的站内标题会有偏差
        （清单写「金鳞岂是池中物」，站内标题是「金麟岂是池中物」），
        标题一旦进指纹，同一部剧就会被当成两条。
        """
        if self.source_item_id:
            return self.source_item_id
        if not self.fingerprint:
            self.fingerprint = fingerprint_of(self.source_id, self.item_uri or self.title)
        return "fp:" + self.fingerprint

    def row_id(self) -> str:
        from ..ids import item_row_id

        return item_row_id(self.source_id, self.stable_key())

    def as_row(self) -> dict:
        """转成 `discovered_item` 表的一行（见 storage/database.py）。"""
        import json

        return {
            "id": self.row_id(),
            "source_id": self.source_id,
            "source_item_id": self.stable_key(),
            "title": self.title,
            "item_uri": self.item_uri or None,
            "published_at": self.published_at or None,
            "filename": self.filename or None,
            "size_bytes": self.size_bytes,
            "media_type": self.media_type or None,
            "fingerprint": self.fingerprint or None,
            "meta_json": json.dumps(self.metadata, ensure_ascii=False) if self.metadata else None,
        }


class SourceAdapter:
    """适配器接口（docs/07 §5 草案）。只实现实测能支撑的部分。"""

    adapter_id: str = ""
    display_name: str = ""

    def capabilities(self) -> dict:
        raise NotImplementedError

    def validate_config(self, config: dict) -> list[str]:
        """返回问题列表；空列表表示配置可用。文案直接给用户看。"""
        raise NotImplementedError

    def check_source(self, item: dict, cfg: dict, log: Any = None) -> Any:
        """检查一部剧在这个源上的最新集。返回引擎的 CheckResult（不改其结构）。"""
        raise NotImplementedError

    def fetch_items(self, config: dict, cfg: dict, cursor: Any = None,
                    log: Any = None) -> dict:
        """按配置取内容列表。返回 {"items": [DiscoveredItem], "cursor": ..., "notes": [...]}。"""
        raise NotImplementedError

    def to_discovered(self, item: dict, result: Any) -> list[DiscoveredItem]:
        """把一次检查结果归一化成标准内容对象。"""
        raise NotImplementedError

    def describe_capabilities(self, short: bool = False) -> str:
        caps = self.capabilities()
        if short:
            pairs = (("supports_pagination", "分页"), ("supports_incremental", "增量"),
                     ("supports_stable_item_id", "稳定ID"), ("supports_item_detail", "详情"),
                     ("supports_direct_download", "直链"), ("requires_authentication", "登录"),
                     ("supports_encrypted_stream", "加密"))
            return " ".join(f"{label}{'✓' if caps.get(key) else '✗'}"
                            for key, label in pairs if key in caps)
        bits = []
        for key in BOOL_CAPABILITY_KEYS:
            if key in caps:
                bits.append(f"{CAPABILITY_LABELS[key]}={'是' if caps[key] else '否'}")
        if caps.get("rate_limit_notes"):
            bits.append(f"频率限制：{caps['rate_limit_notes']}")
        return "；".join(bits)


def check_capabilities(caps: dict) -> list[str]:
    """自检：能力声明是否齐全、类型是否正确。测试与界面都用它。"""
    problems = []
    for key in BOOL_CAPABILITY_KEYS:
        if key not in caps:
            problems.append(f"缺少能力键 {key}")
        elif not isinstance(caps[key], bool):
            problems.append(f"能力键 {key} 不是布尔值")
    if not isinstance(caps.get("rate_limit_notes"), str):
        problems.append("缺少 rate_limit_notes 文本")
    return problems
