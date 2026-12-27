# -*- coding: utf-8 -*-
"""版本族谱：把「同一个基名的所有版本与季」组织成一条线。

为什么需要它：清单里同一个基名常躺着好几条——`韵母攻略2048版`、`韵母攻略2048版第二季`、
`韵母攻略黄果版`。它们各自是独立的追更单元（版本/季不同就是两部片子），但**属于同一部**。
以前这个关系只散落在查重、成片认领、匹配歧义三处判断里，界面上看不出来，人只能靠自己记。

本模块只做两件事，且都只读：

- `build(items)`：按基名分组，给出「这一族有哪些条目、各是第几季/哪一版、本地到第几集」；
- `conflicts(items)`：同族 + 同季 + 同版本标记却出现两条——那多半是重复建了，值得提示。

判断一律复用 `updater_core` 的既有口径（`split_title_tag` / `strip_season` /
`season_from_name` / `normalize_title`），不另立一套规则，免得两边结论打架。
"""
from __future__ import annotations

from typing import Iterable, Optional

import updater_core as core


def parts(name: str) -> dict:
    """把条目的名字拆成 (基名, 版本标记, 季号)。

    基名是「族」的钥匙：`韵母攻略2048版第二季` → 基名 `韵母攻略`、标记 `2048版`、季 2。
    """
    raw = (name or "").strip()
    base_raw, tag = core.split_title_tag(raw)
    base_key = core.normalize_title(core.strip_season(base_raw) or base_raw or raw)
    return {
        "name": raw,
        "base_raw": base_raw or raw,
        "base_key": base_key,
        "tag": tag,
        "tag_key": core.normalize_title(tag),
        "season": int(core.season_from_name(raw) or 0) or 1,
    }


def _member(item: dict) -> dict:
    """族谱里的一个成员：名字 + 版本 + 季 + 本地进度 + 成片名。"""
    info = parts(item.get("name") or "")
    season = int(item.get("season") or 0) or info["season"]
    return {
        "id": str(item.get("id") or ""),
        "name": item.get("name") or "",
        "base_key": info["base_key"],
        "base_raw": info["base_raw"],
        "tag": info["tag"],
        "tag_key": info["tag_key"],
        "season": season,
        "have": int(item.get("have_upto") or 0),
        "file": str(item.get("merged_file") or ""),
        "kind": item.get("kind") or "",
        "enabled": bool(item.get("enabled")),
        "url": item.get("url") or "",
    }


def edges(members: list[dict]) -> list[dict]:
    """按 (基名, 季, 版本标记) 归堆。堆里多于一条 = 同一部同一季同一版出现了两次。"""
    buckets: dict[tuple[str, int, str], list[dict]] = {}
    for m in members:
        buckets.setdefault((m["base_key"], m["season"], m["tag_key"]), []).append(m)
    return [{"base_key": k[0], "season": k[1], "tag_key": k[2], "members": v}
            for k, v in buckets.items()]


def build(items: Iterable[dict]) -> list[dict]:
    """把一个清单建成族谱，按「成员多的族在前、族内按季与版本排序」返回。"""
    members = [_member(i) for i in (items or []) if (i.get("name") or "").strip()]
    by_base: dict[str, list[dict]] = {}
    for m in members:
        if m["base_key"]:
            by_base.setdefault(m["base_key"], []).append(m)

    families: list[dict] = []
    for base_key, rows in by_base.items():
        rows.sort(key=lambda m: (m["season"], m["tag_key"] or ""))
        families.append({
            "base_key": base_key,
            "base": rows[0]["base_raw"] or rows[0]["name"],
            "members": rows,
            "seasons": sorted({m["season"] for m in rows}),
            "tags": sorted({m["tag"] for m in rows if m["tag"]}),
            "dupes": [g for g in edges(rows) if len(g["members"]) > 1],
        })
    families.sort(key=lambda f: (-len(f["members"]), f["base"]))
    return families


def family_of(items: Iterable[dict], item_id: str) -> Optional[dict]:
    """这一条所在的族。"""
    for fam in build(items):
        if any(m["id"] == str(item_id) for m in fam["members"]):
            return fam
    return None


def describe(items: Iterable[dict], item: dict) -> str:
    """一句话说明这条在族里的位置：「韵母攻略」· 2048版 · 第2季（同族 3 条）。"""
    fam = family_of(items, str(item.get("id") or ""))
    info = parts(item.get("name") or "")
    bits = [f"「{fam['base']}」" if fam else f"「{info['base_raw']}」"]
    if info["tag"]:
        bits.append(info["tag"])
    bits.append(f"第 {int(item.get('season') or 0) or info['season']} 季")
    if fam and len(fam["members"]) > 1:
        bits.append(f"同族 {len(fam['members'])} 条")
    return " · ".join(bits)


def conflicts(items: Iterable[dict]) -> list[dict]:
    """同族 + 同季 + 同版却建了两条：可能是重复条目，也可能是两条各追一半。

    不算冲突的情形：一条已经有成片、另一条还没有（改名遗留的空壳由 `dedupe_items` 处理），
    以及其中任意一条被停用（用户有意留着做对照）。
    """
    out: list[dict] = []
    for fam in build(items):
        for group in fam["dupes"]:
            rows = [m for m in group["members"] if m["enabled"]]
            if len(rows) < 2:
                continue
            files = {m["file"] for m in rows if m["file"]}
            if len(files) <= 1:
                continue            # 指向同一个成片：只是名字写了两遍，不是两条追更
            out.append({
                "base": fam["base"],
                "season": group["season"],
                "tag": next((m["tag"] for m in rows if m["tag"]), ""),
                "members": rows,
            })
    return out
