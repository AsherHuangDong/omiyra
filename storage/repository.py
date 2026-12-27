# -*- coding: utf-8 -*-
"""存储边界（Phase 1 / T1.3）。

目的只有一个：让 GUI / CLI **不再直接读写 watchlist.json 等文件**。
本阶段 Repository 是 JSON 后端，内部仍然调用 updater_core 里已经验证过的
实现（含跨进程锁、rev 修订号、旧快照并集），行为一行不改。

P2 换成 SQLite 时，只需要在 REPOSITORY_BACKEND 后面挂一个新实现，
GUI 与 CLI 的调用点不用动。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

import updater_core as _core

# 后端标识：Phase 1 只有 "json"；P2 增加 "sqlite"
REPOSITORY_BACKEND = "json"


# ---------------------------------------------------------------- 清单（items）

def load_config() -> dict:
    """读整份清单+设置。返回带 _rev 的 dict（与 core.load_config 一致）。"""
    return _core.load_config()


def save_config(cfg: dict, keep_disk_settings: bool = False) -> None:
    """整份写回。

    keep_disk_settings=True 表示"设置项以磁盘为准"（引擎收尾写回必须用它，
    否则会把界面刚改的每日定时覆盖回旧值）。
    """
    _core.save_config(cfg, keep_disk_settings=keep_disk_settings)


def load_items() -> list[dict]:
    return list(_core.load_config().get("items") or [])


def get_item(item_id: str) -> Optional[dict]:
    for item in load_items():
        if str(item.get("id")) == str(item_id):
            return item
    return None


def add_item(item: dict) -> bool:
    """新增一条。已存在同 id 时不重复插入，返回 False。

    走"读-改-写"，因此和其它进程并发时依赖 config_lock 与 rev 并集。
    """
    if not isinstance(item, dict) or not item.get("id"):
        raise ValueError("item 必须带 id")
    cfg = _core.load_config()
    for old in cfg.get("items") or []:
        if str(old.get("id")) == str(item["id"]):
            return False
    cfg.setdefault("items", []).append(item)
    _core.save_config(cfg)
    return True


def patch_item(item_id: str, fields: dict) -> bool:
    """按 id 改若干字段。找不到返回 False。"""
    if not isinstance(fields, dict):
        raise ValueError("fields 必须是 dict")
    cfg = _core.load_config()
    hit = None
    for item in cfg.get("items") or []:
        if str(item.get("id")) == str(item_id):
            hit = item
            break
    if hit is None:
        return False
    hit.update(fields)
    _core.save_config(cfg)
    return True


def delete_item(item_id: str, cfg: Optional[dict] = None) -> bool:
    """精确删除一条（不会整份覆盖，别处新增的条目不会被抹掉）。"""
    return _core.delete_item(item_id, cfg)


# ---------------------------------------------------------------- 设置

def load_settings() -> dict:
    return dict(_core.load_config().get("settings") or {})


def save_settings(patch: dict, cfg: Optional[dict] = None) -> dict:
    """只改设置段。传入 cfg 时同步改内存对象（GUI 用它避免 reload）。"""
    if not isinstance(patch, dict):
        raise ValueError("patch 必须是 dict")
    cfg = cfg or _core.load_config()
    cfg.setdefault("settings", {}).update(patch)
    _core.save_config(cfg)
    return cfg


# ---------------------------------------------------------------- 运行状态

def load_state() -> dict:
    return _core.load_state()


def save_state(state: dict) -> None:
    _core.save_state(state)


# ---------------------------------------------------------------- 运行历史

def load_runs() -> list[dict]:
    return _core.load_runs()


def append_run(record: dict) -> None:
    _core.append_run_record(record)


# ---------------------------------------------------------------- 诊断

def describe() -> dict:
    """给 /status 与测试用：当前后端、数据文件位置、条目数。"""
    items = load_items()
    return {
        "backend": REPOSITORY_BACKEND,
        "config_file": str(_core.CONFIG_FILE),
        "items": len(items),
        "enabled": sum(1 for i in items if i.get("enabled")),
    }
