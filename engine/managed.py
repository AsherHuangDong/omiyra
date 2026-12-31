# -*- coding: utf-8 -*-
"""受管文件清单（P5 / T5.3、T5.6）。

"受管"= 这个文件是本程序写出或明确认领的。只有受管文件允许被覆盖/清理；
不在清单里的一律当成用户的文件，绝不覆盖。

为什么需要它：改造前合并只判断"目标路径是不是旧成片"，没有这个概念。
一旦目标路径上恰好有用户自己放的同名文件（以前手动下过一集、或从别处拷来的
版本），`os.replace` 会直接把它吞掉，而且不给任何提示。

实现原则与 P4 的文件对账一致：**清单只是旁证，判断永远以磁盘实况为准**。
所以这里的每一次写库都吞异常——库坏了、被锁了，最多是"这次没登记上"，
绝不能让追更因此中断；而 `is_managed` 出错时返回 False，落位会退到唯一名，
宁可多一个 `_1` 也不覆盖。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional

from storage import database as db

OUTPUT = "output"
MATERIAL = "material"
TEMP = "temp"

# v1.15.12：多集并行下载时，几个下载线程会同时往受管清单里登记。
# SQLite 同一时刻只允许一个写者，撞上就是 database is locked —— 登记失败虽然
# 只是"少一条旁证"，但并发下丢登记会让"能不能覆盖同名文件"的判断变得不可预测。
# 进程内先排个队，代价是几十毫秒，换的是清单一致性。
_WRITE_LOCK = threading.RLock()


def _path_key(path) -> str:
    return db.norm_key(path)


def mark(path, kind: str = OUTPUT, item_id: str = "", origin: str = "",
         size_bytes: Optional[int] = None, db_path=None) -> bool:
    """登记一个受管文件。失败返回 False，不抛异常。"""
    if not path:
        return False
    try:
        with _WRITE_LOCK:
            conn = db.open_db(db_path)
            try:
                db.mark_managed(conn, path, kind=kind, item_id=item_id, origin=origin,
                                size_bytes=size_bytes)
            finally:
                conn.close()
        return True
    except Exception:  # noqa: BLE001  —— 登记失败只是少一条旁证
        return False


def is_managed(path, db_path=None) -> bool:
    """是否受管。任何异常都返回 False（= 不覆盖）。"""
    if not path:
        return False
    try:
        conn = db.open_db(db_path)
        try:
            return db.is_managed(conn, path)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return False


def unmark(path, db_path=None) -> bool:
    try:
        conn = db.open_db(db_path)
        try:
            return db.unmark_managed(conn, path) > 0
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return False


def mark_output(path, item: Optional[dict] = None, origin: str = "merge",
                db_path=None) -> bool:
    """成片落位后的登记（带剧名/条目 id，方便反查）。"""
    item = item or {}
    size = None
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = None
    return mark(path, kind=OUTPUT, item_id=str(item.get("id") or ""), origin=origin,
                size_bytes=size, db_path=db_path)


def claim_existing(paths, item: Optional[dict] = None, origin: str = "claim",
                   db_path=None) -> int:
    """认领一批"以前就是本程序产出、但还没登记"的成片（首次升级时用）。

    只认领调用方明确给出的路径——典型来源是清单里记着的老成片。
    绝不能拿"目录里扫到的所有视频"来认领，那等于把用户自己的片子标成可覆盖。
    """
    count = 0
    for path in paths or []:
        if not path:
            continue
        if not Path(path).exists():
            continue
        if mark_output(path, item=item, origin=origin, db_path=db_path):
            count += 1
    return count


def list_all(kind: str = "", item_id: str = "", limit: int = 0, db_path=None) -> list[dict]:
    try:
        conn = db.open_db(db_path)
        try:
            return db.list_managed(conn, kind=kind, item_id=item_id, limit=limit)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return []


def counts(db_path=None) -> dict:
    try:
        conn = db.open_db(db_path)
        try:
            return db.count_managed(conn)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return {}


def path_key(path) -> str:
    return _path_key(path)


# ---------------------------------------------------------------------- 对账与清理策略（T5.6）
TEMP_TTL_HOURS = 24


def _age_hours(stamp: str, now: Optional[float] = None) -> float:
    """`last_seen_at`（"%Y-%m-%d %H:%M:%S" 本地时间）距今多少小时。读不出就当很老。"""
    text = str(stamp or "").strip()
    if not text:
        return 1e9
    try:
        parsed = time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return 1e9
    return max(0.0, ((now or time.time()) - parsed) / 3600.0)


def audit(db_path=None) -> dict:
    """对账清单与磁盘实况：哪些记录已失效（文件不在了）、哪些是临时件。"""
    rows = list_all(db_path=db_path)
    missing: list[dict] = []
    by_kind: dict[str, int] = {}
    for row in rows:
        kind = str(row.get("kind") or OUTPUT)
        by_kind[kind] = by_kind.get(kind, 0) + 1
        try:
            exists = Path(str(row.get("file_path") or "")).exists()
        except OSError:
            exists = False
        if not exists:
            missing.append(row)
    return {
        "total": len(rows),
        "by_kind": by_kind,
        "missing": missing,
        "rows": rows,
    }


def plan_cleanup(ttl_hours: float = TEMP_TTL_HOURS, db_path=None) -> dict:
    """清理计划。只出候选，不删任何东西——真正删除由调用方（GUI/CLI）确认后执行。

    策略（与 T5.6 一致）：
    - 记录失效（文件已不在）→ 从清单里摘掉，纯粹是清旁证；
    - `temp` 类且超过 TTL → 可删，因为它是本程序的中间件；
    - `output` / `material` → 一律不动，它们的清理时机由追更流程决定，
      擅自删会删掉用户的成片。
    """
    info = audit(db_path=db_path)
    now = None
    stale: list[dict] = []
    for row in info["rows"]:
        if str(row.get("kind") or "") != TEMP:
            continue
        if row in info["missing"]:
            continue
        if _age_hours(row.get("last_seen_at"), now) >= float(ttl_hours):
            stale.append(row)
    return {
        "missing": info["missing"],
        "stale_temp": stale,
        "total": info["total"],
        "by_kind": info["by_kind"],
        "ttl_hours": float(ttl_hours),
    }


def forget_missing(db_path=None) -> int:
    """把"记录还在、文件没了"的条目从清单摘掉。返回摘掉几条。"""
    removed = 0
    for row in audit(db_path=db_path)["missing"]:
        if unmark(row.get("file_path"), db_path=db_path):
            removed += 1
    return removed


def describe_policy(ttl_hours: float = TEMP_TTL_HOURS) -> str:
    return (
        "受管文件清单只记录本程序自己写出或认领的文件，用来决定"
        "“这个同名文件能不能覆盖”。\n"
        f"清理策略：临时件超过 {ttl_hours:g} 小时未使用可清理；"
        "成片与素材不在清理范围（由追更流程在合并成功后处理）；"
        "文件已不在的记录会被从清单摘掉。"
    )
