# -*- coding: utf-8 -*-
"""SQLite 索引库（P2 起使用）。

定位很清楚：**数据库只是索引，磁盘才是真相**。库里存的是"有哪些文件、它们属于哪部剧、
上次看到时是什么样"，一旦和磁盘不一致，以磁盘扫描结果为准，不回写磁盘。

当前只建三张表（见 docs/06 §2，P2 范围）：
- asset        一部剧 / 一个媒体资产
- file_record  磁盘上的一个视频文件
- app_setting  键值设置

约定：
- 所有写操作走短事务，`busy_timeout` 保证 GUI 与引擎两个进程同时写时不至于立刻抛 locked；
- 路径唯一性用 `path_key`（normcase + 绝对路径），`file_path` 保留原始大小写用于展示；
- 迁移只增不改，`schema_migrations` 记录已应用的版本，重复打开幂等。
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Iterable, Optional

DB_NAME = "library.db"
DB_PATH = Path(__file__).resolve().parent.parent / DB_NAME

SCHEMA_VERSION = 2

# 一次事务里最多等 5 秒锁，超时抛 sqlite3.OperationalError（调用方决定是否重试）
BUSY_TIMEOUT_MS = 5000

_MIGRATION_1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL,
    note       TEXT
);

CREATE TABLE IF NOT EXISTS asset (
    id             TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    season         INTEGER NOT NULL DEFAULT 1,
    media_type     TEXT NOT NULL DEFAULT 'video',
    kind           TEXT,
    have_upto      INTEGER NOT NULL DEFAULT 0,
    enabled        INTEGER NOT NULL DEFAULT 1,
    source_id      TEXT,
    source_item_id TEXT,
    status         TEXT NOT NULL DEFAULT 'active',
    meta_json      TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_title ON asset(title, season);

CREATE TABLE IF NOT EXISTS file_record (
    id                 TEXT PRIMARY KEY,
    asset_id           TEXT REFERENCES asset(id) ON DELETE SET NULL,
    file_path          TEXT NOT NULL,
    path_key           TEXT NOT NULL UNIQUE,
    filename           TEXT NOT NULL,
    extension          TEXT,
    size_bytes         INTEGER,
    checksum_algorithm TEXT,
    checksum           TEXT,
    duration           REAL,
    width              INTEGER,
    height             INTEGER,
    file_status        TEXT NOT NULL DEFAULT 'OK',
    last_verified_at   TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_file_asset ON file_record(asset_id);
CREATE INDEX IF NOT EXISTS idx_file_status ON file_record(file_status);

CREATE TABLE IF NOT EXISTS app_setting (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_MIGRATION_2 = """
CREATE TABLE IF NOT EXISTS source (
    id            TEXT PRIMARY KEY,
    adapter_id    TEXT NOT NULL,
    name          TEXT NOT NULL,
    config_json   TEXT,
    enabled       INTEGER NOT NULL DEFAULT 1,
    status        TEXT NOT NULL DEFAULT 'unknown',
    last_check_at TEXT,
    last_error    TEXT,
    last_note     TEXT,
    meta_json     TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_adapter ON source(adapter_id);

CREATE TABLE IF NOT EXISTS discovered_item (
    id             TEXT PRIMARY KEY,
    source_id      TEXT NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    source_item_id TEXT NOT NULL,
    title          TEXT NOT NULL,
    item_uri       TEXT,
    published_at   TEXT,
    filename       TEXT,
    size_bytes     INTEGER,
    media_type     TEXT,
    fingerprint    TEXT,
    meta_json      TEXT,
    first_seen_at  TEXT NOT NULL,
    last_seen_at   TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_discovered_source_item
    ON discovered_item(source_id, source_item_id);
CREATE INDEX IF NOT EXISTS idx_discovered_title ON discovered_item(title);
"""

MIGRATIONS: tuple[tuple[int, str], ...] = ((1, _MIGRATION_1), (2, _MIGRATION_2))

_ASSET_SQL = """
    INSERT INTO asset(id, title, season, media_type, kind, have_upto, enabled,
                      source_id, source_item_id, status, meta_json, created_at, updated_at)
    VALUES (:id, :title, :season, :media_type, :kind, :have_upto, :enabled,
            :source_id, :source_item_id, :status, :meta_json, :created_at, :updated_at)
    ON CONFLICT(id) DO UPDATE SET
        title=excluded.title, season=excluded.season, media_type=excluded.media_type,
        kind=excluded.kind, have_upto=excluded.have_upto, enabled=excluded.enabled,
        source_id=excluded.source_id, source_item_id=excluded.source_item_id,
        status=excluded.status, meta_json=excluded.meta_json, updated_at=excluded.updated_at
"""

_FILE_SQL = """
    INSERT INTO file_record(id, asset_id, file_path, path_key, filename, extension,
                            size_bytes, checksum_algorithm, checksum, duration, width, height,
                            file_status, last_verified_at, created_at, updated_at)
    VALUES (:id, :asset_id, :file_path, :path_key, :filename, :extension,
            :size_bytes, :checksum_algorithm, :checksum, :duration, :width, :height,
            :file_status, :last_verified_at, :created_at, :updated_at)
    ON CONFLICT(path_key) DO UPDATE SET
        asset_id=excluded.asset_id, file_path=excluded.file_path, filename=excluded.filename,
        extension=excluded.extension, size_bytes=excluded.size_bytes,
        duration=COALESCE(excluded.duration, file_record.duration),
        width=COALESCE(excluded.width, file_record.width),
        height=COALESCE(excluded.height, file_record.height),
        file_status=excluded.file_status, last_verified_at=excluded.last_verified_at,
        updated_at=excluded.updated_at
"""


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    """打开（必要时创建）索引库。调用方负责 close()。"""
    target = Path(path or DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=BUSY_TIMEOUT_MS / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL：允许 GUI 读的同时引擎写；写入仍然是短事务
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not row:
        return 0
    got = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    return int(got or 0)


def init_db(conn: sqlite3.Connection) -> int:
    """把库升到 SCHEMA_VERSION。已是最新时什么都不做（幂等）。"""
    current = schema_version(conn)
    for version, sql in MIGRATIONS:
        if version <= current:
            continue
        with conn:                      # 单条迁移一个事务，失败自动回滚
            conn.executescript(sql)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations(version, applied_at, note) VALUES (?,?,?)",
                (version, now_text(), f"migration {version}"),
            )
    return schema_version(conn)


def open_db(path: Optional[Path] = None) -> sqlite3.Connection:
    conn = connect(path)
    init_db(conn)
    return conn


def table_counts(conn: sqlite3.Connection) -> dict:
    out = {}
    for name in ("asset", "file_record", "app_setting", "source", "discovered_item",
                 "schema_migrations"):
        try:
            out[name] = int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
        except sqlite3.DatabaseError:
            out[name] = -1
    return out


def describe(path: Optional[Path] = None) -> dict:
    """给界面/自检用的状态摘要，不抛异常。"""
    target = Path(path or DB_PATH)
    info = {"path": str(target), "exists": target.exists(), "schema_version": 0, "tables": {}}
    if not target.exists():
        return info
    try:
        conn = connect(target)
    except sqlite3.DatabaseError as exc:
        info["error"] = str(exc)
        return info
    try:
        info["schema_version"] = schema_version(conn)
        info["tables"] = table_counts(conn)
    finally:
        conn.close()
    return info


def norm_key(file_path: str | os.PathLike) -> str:
    """路径唯一键：绝对化 + normcase，Windows 下大小写与分隔符差异视为同一文件。"""
    return os.path.normcase(os.path.abspath(str(file_path)))


# ---------------------------------------------------------------- 写入（短事务）

def _asset_params(row: dict, ts: str) -> dict:
    return {
        "id": str(row["id"]),
        "title": str(row["title"]),
        "season": int(row.get("season") or 1),
        "media_type": row.get("media_type") or "video",
        "kind": row.get("kind"),
        "have_upto": int(row.get("have_upto") or 0),
        "enabled": 1 if row.get("enabled", True) else 0,
        "source_id": row.get("source_id"),
        "source_item_id": row.get("source_item_id"),
        "status": row.get("status") or "active",
        "meta_json": row.get("meta_json"),
        "created_at": row.get("created_at") or ts,
        "updated_at": ts,
    }


def _file_params(row: dict, ts: str) -> dict:
    path = str(row["file_path"])
    return {
        "id": str(row["id"]),
        "asset_id": row.get("asset_id"),
        "file_path": path,
        "path_key": row.get("path_key") or norm_key(path),
        "filename": row.get("filename") or Path(path).name,
        "extension": (row.get("extension") or Path(path).suffix).lower() or None,
        "size_bytes": row.get("size_bytes"),
        "checksum_algorithm": row.get("checksum_algorithm"),
        "checksum": row.get("checksum"),
        "duration": row.get("duration"),
        "width": row.get("width"),
        "height": row.get("height"),
        "file_status": row.get("file_status") or "OK",
        "last_verified_at": row.get("last_verified_at") or ts,
        "created_at": row.get("created_at") or ts,
        "updated_at": ts,
    }


def upsert_assets_many(conn: sqlite3.Connection, rows: Iterable[dict]) -> int:
    """批量写资产，整个批次一个事务。返回写入条数。"""
    ts = now_text()
    params = [_asset_params(r, ts) for r in rows]
    if not params:
        return 0
    with conn:
        conn.executemany(_ASSET_SQL, params)
    return len(params)


def upsert_files_many(conn: sqlite3.Connection, rows: Iterable[dict]) -> int:
    """批量写文件记录，整个批次一个事务。返回写入条数。"""
    ts = now_text()
    params = [_file_params(r, ts) for r in rows]
    if not params:
        return 0
    with conn:
        conn.executemany(_FILE_SQL, params)
    return len(params)


def upsert_asset(conn: sqlite3.Connection, row: dict) -> None:
    """写一条资产（单条 = 批量的特例）。"""
    upsert_assets_many(conn, [row])


def upsert_file(conn: sqlite3.Connection, row: dict) -> None:
    """写一条文件记录（单条 = 批量的特例）。"""
    upsert_files_many(conn, [row])


def set_setting(conn: sqlite3.Connection, key: str, value_json: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO app_setting(key, value_json, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (key, value_json, now_text()),
        )


def get_setting(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value_json FROM app_setting WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def mark_missing(conn: sqlite3.Connection, path_keys: Iterable[str]) -> int:
    """把一批 path_key 标成 MISSING。只改状态，不删记录。"""
    keys = list(path_keys)
    if not keys:
        return 0
    ts = now_text()
    n = 0
    with conn:
        for key in keys:
            cur = conn.execute(
                "UPDATE file_record SET file_status='MISSING', updated_at=?, last_verified_at=? "
                "WHERE path_key=? AND file_status<>'MISSING'",
                (ts, ts, key),
            )
            n += cur.rowcount
    return n


def note_seen(conn: sqlite3.Connection, path_keys: Iterable[str]) -> int:
    """把一批 path_key 标回 OK（文件又出现了）。"""
    keys = list(path_keys)
    if not keys:
        return 0
    ts = now_text()
    n = 0
    with conn:
        for key in keys:
            cur = conn.execute(
                "UPDATE file_record SET file_status='OK', updated_at=?, last_verified_at=? "
                "WHERE path_key=? AND file_status<>'OK'",
                (ts, ts, key),
            )
            n += cur.rowcount
    return n


# ---------------------------------------------------------------- 来源与发现条目（P3）

_SOURCE_SQL = """
    INSERT INTO source(id, adapter_id, name, config_json, enabled, status,
                       last_check_at, last_error, last_note, meta_json, created_at, updated_at)
    VALUES (:id, :adapter_id, :name, :config_json, :enabled, :status,
            :last_check_at, :last_error, :last_note, :meta_json, :created_at, :updated_at)
    ON CONFLICT(id) DO UPDATE SET
        adapter_id=excluded.adapter_id, name=excluded.name, config_json=excluded.config_json,
        enabled=excluded.enabled, status=excluded.status,
        last_check_at=COALESCE(excluded.last_check_at, source.last_check_at),
        last_error=excluded.last_error, last_note=excluded.last_note,
        meta_json=excluded.meta_json, updated_at=excluded.updated_at
"""

# 唯一键是 (source_id, source_item_id)：同一条目重复发现只更新时间，不产生第二行。
# 没有稳定 id 的来源由调用方用 fingerprint 充当 source_item_id（见 adapters/base.py）。
_DISCOVERED_SQL = """
    INSERT INTO discovered_item(id, source_id, source_item_id, title, item_uri, published_at,
                                filename, size_bytes, media_type, fingerprint, meta_json,
                                first_seen_at, last_seen_at)
    VALUES (:id, :source_id, :source_item_id, :title, :item_uri, :published_at,
            :filename, :size_bytes, :media_type, :fingerprint, :meta_json,
            :first_seen_at, :last_seen_at)
    ON CONFLICT(source_id, source_item_id) DO UPDATE SET
        title=excluded.title, item_uri=excluded.item_uri,
        published_at=COALESCE(excluded.published_at, discovered_item.published_at),
        filename=COALESCE(excluded.filename, discovered_item.filename),
        size_bytes=COALESCE(excluded.size_bytes, discovered_item.size_bytes),
        media_type=COALESCE(excluded.media_type, discovered_item.media_type),
        fingerprint=COALESCE(excluded.fingerprint, discovered_item.fingerprint),
        meta_json=COALESCE(excluded.meta_json, discovered_item.meta_json),
        last_seen_at=excluded.last_seen_at
"""


def _source_params(row: dict, ts: str) -> dict:
    return {
        "id": str(row["id"]),
        "adapter_id": str(row["adapter_id"]),
        "name": str(row["name"]),
        "config_json": row.get("config_json"),
        "enabled": 1 if row.get("enabled", True) else 0,
        "status": row.get("status") or "unknown",
        "last_check_at": row.get("last_check_at"),
        "last_error": row.get("last_error") or "",
        "last_note": row.get("last_note") or "",
        "meta_json": row.get("meta_json"),
        "created_at": row.get("created_at") or ts,
        "updated_at": ts,
    }


def upsert_source(conn: sqlite3.Connection, row: dict) -> None:
    with conn:
        conn.execute(_SOURCE_SQL, _source_params(row, now_text()))


def get_source(conn: sqlite3.Connection, source_id: str) -> Optional[dict]:
    row = conn.execute("SELECT * FROM source WHERE id=?", (source_id,)).fetchone()
    return dict(row) if row else None


def list_sources(conn: sqlite3.Connection, enabled_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM source"
    if enabled_only:
        sql += " WHERE enabled=1"
    sql += " ORDER BY enabled DESC, name"
    return [dict(r) for r in conn.execute(sql)]


def set_source_enabled(conn: sqlite3.Connection, source_id: str, enabled: bool) -> int:
    with conn:
        cur = conn.execute("UPDATE source SET enabled=?, updated_at=? WHERE id=?",
                           (1 if enabled else 0, now_text(), source_id))
    return cur.rowcount


def delete_source(conn: sqlite3.Connection, source_id: str) -> int:
    """删来源会级联删它的发现条目（外键 ON DELETE CASCADE）。"""
    with conn:
        cur = conn.execute("DELETE FROM source WHERE id=?", (source_id,))
    return cur.rowcount


def record_source_check(conn: sqlite3.Connection, source_id: str, status: str,
                        error: str = "", note: str = "") -> int:
    """记一次检查结果：状态、时间、错误。不动启停。"""
    with conn:
        cur = conn.execute(
            "UPDATE source SET status=?, last_check_at=?, last_error=?, last_note=?, updated_at=? "
            "WHERE id=?",
            (status or "unknown", now_text(), error or "", note or "", now_text(), source_id),
        )
    return cur.rowcount


def upsert_discovered_many(conn: sqlite3.Connection, rows: Iterable[dict]) -> int:
    ts = now_text()
    params = []
    for row in rows:
        params.append({
            "id": str(row["id"]),
            "source_id": str(row["source_id"]),
            "source_item_id": str(row["source_item_id"]),
            "title": str(row.get("title") or ""),
            "item_uri": row.get("item_uri"),
            "published_at": row.get("published_at"),
            "filename": row.get("filename"),
            "size_bytes": row.get("size_bytes"),
            "media_type": row.get("media_type"),
            "fingerprint": row.get("fingerprint"),
            "meta_json": row.get("meta_json"),
            "first_seen_at": row.get("first_seen_at") or ts,
            "last_seen_at": ts,
        })
    if not params:
        return 0
    with conn:
        conn.executemany(_DISCOVERED_SQL, params)
    return len(params)


def list_discovered(conn: sqlite3.Connection, source_id: str = "", limit: int = 0) -> list[dict]:
    if source_id:
        rows = conn.execute(
            "SELECT * FROM discovered_item WHERE source_id=? ORDER BY last_seen_at DESC",
            (source_id,))
    else:
        rows = conn.execute("SELECT * FROM discovered_item ORDER BY last_seen_at DESC")
    out = [dict(r) for r in rows]
    return out[:limit] if limit else out
