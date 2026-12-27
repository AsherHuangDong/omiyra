"""索引库与清单的备份 / 恢复（P5 / T5.5）。

两件事要分清，界面和日志里必须写清楚：
- **数据库备份**：`library.db`（索引）+ `watchlist.json` / `state.json`（清单与状态）。
  这些是程序自己产生的元数据，丢了要重新扫、重新对账，所以必须能备份。
- **媒体文件备份**：成片和素材本身。程序**不**做这件事——几个 TB 的视频
  复制一遍不现实，也不该由追更工具替用户决定放在哪。界面提示用户自行用
  资源管理器或同步盘处理。

`library.db` 用 SQLite 官方的 Backup API（`Connection.backup`），不是 `copy2`：
备份时库可能正被另一个进程（GUI 或引擎）打开，直接拷文件会拿到半截数据库
或干脆被 Windows 拒绝。
"""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Optional

from storage import database as db

BACKUP_DIRNAME = "backups"
KEEP_BACKUPS = 10
JSON_FILES = ("watchlist.json", "state.json")


def backup_dir(tool_dir) -> Path:
    return Path(tool_dir) / BACKUP_DIRNAME


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _free_name(folder: Path, name: str) -> Path:
    """同一秒内连续备份会撞同名——而"恢复前自保"正好会和要恢复的那份撞上，
    一旦覆盖就等于把要恢复的数据亲手删了。所以文件名必须唯一。"""
    target = folder / name
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    for index in range(1, 1000):
        candidate = folder / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"{name} 的同名备份过多")  # pragma: no cover


def backup_database(db_path, tool_dir=None, keep: int = KEEP_BACKUPS) -> dict:
    """备份索引库。返回 {path, bytes, seconds, kept, pruned}。"""
    db_path = Path(db_path)
    if not db_path.exists():
        return {"path": "", "bytes": 0, "seconds": 0.0, "kept": 0, "pruned": 0,
                "skipped": "索引库还不存在，无需备份"}
    target_dir = backup_dir(tool_dir or db_path.parent)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = _free_name(target_dir, f"library-{_stamp()}.db")
    started = time.time()
    source = sqlite3.connect(str(db_path))
    try:
        dest = sqlite3.connect(str(target))
        try:
            source.backup(dest)   # 官方 Backup API：一致性快照，不受写入干扰
        finally:
            dest.close()
    finally:
        source.close()
    pruned = prune_backups(target_dir, keep=keep)
    return {
        "path": str(target),
        "bytes": target.stat().st_size if target.exists() else 0,
        "seconds": round(time.time() - started, 2),
        "kept": len(list_backups(tool_dir or db_path.parent)),
        "pruned": pruned,
    }


def backup_json(tool_dir, names=JSON_FILES) -> list[str]:
    """复制清单与状态文件。文件不存在就跳过。"""
    tool_dir = Path(tool_dir)
    target_dir = backup_dir(tool_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = _stamp()
    written: list[str] = []
    for name in names:
        source = tool_dir / name
        if not source.exists():
            continue
        target = _free_name(target_dir, f"{Path(name).stem}-{stamp}{Path(name).suffix}")
        shutil.copy2(source, target)
        written.append(str(target))
    return written


def list_backups(tool_dir) -> list[dict]:
    folder = backup_dir(tool_dir)
    if not folder.exists():
        return []
    rows = []
    for path in sorted(folder.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            rows.append({"path": str(path), "bytes": path.stat().st_size,
                         "mtime": time.strftime("%Y-%m-%d %H:%M:%S",
                                                time.localtime(path.stat().st_mtime))})
        except OSError:
            continue
    return rows


def prune_backups(folder, keep: int = KEEP_BACKUPS) -> int:
    """只保留最近 N 份数据库备份（同名前缀的 JSON 备份按时间一起清）。"""
    folder = Path(folder)
    if keep <= 0 or not folder.exists():
        return 0
    files = sorted(folder.glob("library-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for path in files[keep:]:
        with contextlib.suppress(OSError):
            path.unlink()
            removed += 1
    # JSON 备份跟着数据库备份的份数走，避免只有库没有清单、或反过来
    for pattern in ("watchlist-*.json", "state-*.json"):
        items = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in items[keep:]:
            with contextlib.suppress(OSError):
                path.unlink()
                removed += 1
    return removed


def restore_database(backup_path, db_path, tool_dir=None) -> dict:
    """把一份备份恢复成当前索引库。恢复前先把现库另存一份，绝不覆盖唯一副本。"""
    backup_path = Path(backup_path)
    db_path = Path(db_path)
    if not backup_path.exists():
        raise FileNotFoundError(str(backup_path))
    safety = None
    if db_path.exists():
        info = backup_database(db_path, tool_dir or db_path.parent)
        safety = info.get("path") or None
    source = sqlite3.connect(str(backup_path))
    try:
        dest = sqlite3.connect(str(db_path))
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    version = 0
    with contextlib.suppress(Exception):
        conn = db.open_db(db_path)
        try:
            version = db.schema_version(conn)
        finally:
            conn.close()
    return {"restored_from": str(backup_path), "db_path": str(db_path),
            "safety_copy": safety, "schema_version": version}


def describe_policy(tool_dir) -> str:
    """给界面用的一段说明：备份什么、不备份什么。"""
    return (
        f"数据库备份只包含索引库和清单（library.db、watchlist.json、state.json），"
        f"保存到 {backup_dir(tool_dir)}，最多保留 {KEEP_BACKUPS} 份。\n"
        "媒体文件（成片与素材）不在这里备份——它们体积大且位置由你决定，"
        "请自行用资源管理器或同步盘处理。"
    )
