# -*- coding: utf-8 -*-
"""SQLite 索引库（P2 起使用）。

定位很清楚：**数据库只是索引，磁盘才是真相**。库里存的是"有哪些文件、它们属于哪部剧、
上次看到时是什么样"，一旦和磁盘不一致，以磁盘扫描结果为准，不回写磁盘。

表（见 docs/06 §2）：
- asset        一部剧 / 一个媒体资产            （P2）
- file_record  磁盘上的一个视频文件              （P2）
- app_setting  键值设置                          （P2）
- source       内容来源                          （P3）
- discovered_item 来源发现的内容条目             （P3）
- task         一次具体执行（P4，虚拟任务：一轮运行 = 一个 run 任务 + 每部一个子任务）
- task_event   任务状态变化的时间线              （P4）
- file_operation 文件操作记录，用于崩溃后对账     （P4）
- activity_log 活动日志（与文本日志双写）        （P4）

约定：
- 所有写操作走短事务，`busy_timeout` 保证 GUI 与引擎两个进程同时写时不至于立刻抛 locked；
- 路径唯一性用 `path_key`（normcase + 绝对路径），`file_path` 保留原始大小写用于展示；
- 迁移只增不改，`schema_migrations` 记录已应用的版本，重复打开幂等。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Iterable, Optional

from storage import dbguard

DB_NAME = "library.db"


def default_db_path() -> Path:
    """索引库的默认位置：**数据目录**里的 library.db。

    不能用 `Path(__file__).parent.parent`：打包成 onedir 后这个文件在
    `_internal\\storage\\database.py`，那样算出来的是 `_internal\\library.db`，
    于是界面读一个库、引擎（按 TOOL_DIR）写另一个库，任务页永远是空的。
    数据目录以 `updater_core.TOOL_DIR` 为准（源码=项目根，exe=程序目录）。

    测试模式（v1.15.7）：一旦 `OMIYRA_TEST_MODE=1` 且有沙箱根，默认库直接落到
    沙箱根里——测试进程哪怕什么环境变量都没设，也拿不到真实库（第 8 轮那次
    6 条假条目就是"默认路径=真实库"造成的）。
    """
    sandbox = dbguard.sandbox_root()
    if sandbox and dbguard.test_mode():
        return Path(sandbox) / DB_NAME
    try:
        from updater_core import TOOL_DIR as _tool_dir   # 延迟导入：避免 storage ←→ core 循环
        return Path(_tool_dir) / DB_NAME
    except Exception:  # noqa: BLE001 —— 单独用 storage 做脚本/测试时退化成源码布局
        if getattr(sys, "frozen", False):               # 万一 core 还没加载就先按 exe 目录算
            return Path(sys.executable).resolve().parent / DB_NAME
        return Path(__file__).resolve().parent.parent / DB_NAME


DB_PATH = default_db_path()

SCHEMA_VERSION = 7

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

_MIGRATION_3 = """
CREATE TABLE IF NOT EXISTS task (
    id                  TEXT PRIMARY KEY,
    task_type           TEXT NOT NULL,
    parent_id           TEXT REFERENCES task(id) ON DELETE CASCADE,
    item_id             TEXT,
    asset_id            TEXT,
    source_id           TEXT,
    discovered_item_id  TEXT,
    title               TEXT NOT NULL,
    status              TEXT NOT NULL,
    status_note         TEXT,
    target_path         TEXT,
    temp_path           TEXT,
    progress            REAL NOT NULL DEFAULT 0,
    downloaded_bytes    INTEGER NOT NULL DEFAULT 0,
    total_bytes         INTEGER,
    retry_count         INTEGER NOT NULL DEFAULT 0,
    max_retries         INTEGER NOT NULL DEFAULT 3,
    cancel_requested    INTEGER NOT NULL DEFAULT 0,
    error_code          TEXT,
    error_message       TEXT,
    created_at          TEXT NOT NULL,
    started_at          TEXT,
    completed_at        TEXT,
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_status ON task(status);
CREATE INDEX IF NOT EXISTS idx_task_parent ON task(parent_id);
CREATE INDEX IF NOT EXISTS idx_task_item ON task(item_id);
CREATE INDEX IF NOT EXISTS idx_task_created ON task(created_at);

CREATE TABLE IF NOT EXISTS task_event (
    id           TEXT PRIMARY KEY,
    task_id      TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    seq          INTEGER NOT NULL,
    event_type   TEXT NOT NULL,
    old_status   TEXT,
    new_status   TEXT,
    message      TEXT,
    details_json TEXT,
    created_at   TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_event_seq ON task_event(task_id, seq);

CREATE TABLE IF NOT EXISTS file_operation (
    id             TEXT PRIMARY KEY,
    task_id        TEXT,
    operation_type TEXT NOT NULL,
    source_path    TEXT,
    target_path    TEXT,
    temp_path      TEXT,
    status         TEXT NOT NULL,
    checksum       TEXT,
    expected_bytes INTEGER,
    error_message  TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fileop_status ON file_operation(status);
CREATE INDEX IF NOT EXISTS idx_fileop_target ON file_operation(target_path);
CREATE INDEX IF NOT EXISTS idx_fileop_created ON file_operation(created_at);

CREATE TABLE IF NOT EXISTS activity_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    level        TEXT NOT NULL,
    event_type   TEXT NOT NULL,
    object_type  TEXT,
    object_id    TEXT,
    message      TEXT NOT NULL,
    details_json TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_log(created_at);
CREATE INDEX IF NOT EXISTS idx_activity_object ON activity_log(object_type, object_id);
"""

# P5（v4）：受管文件清单。只登记"本程序写出/认领的文件"，冲突处理据此判断
# 能不能覆盖——不在清单里的东西一律不碰。
_MIGRATION_4 = """
CREATE TABLE IF NOT EXISTS managed_file (
    path_key      TEXT PRIMARY KEY,
    file_path     TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'output',
    item_id       TEXT,
    origin        TEXT,
    size_bytes    INTEGER,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_managed_kind ON managed_file(kind);
CREATE INDEX IF NOT EXISTS idx_managed_item ON managed_file(item_id);
"""

# U2（v5）：来源级检查间隔。0 = 不单独按间隔检查（只随整轮追更），
# 老库升级后默认 0，行为与升级前完全一致。
_MIGRATION_5 = """
ALTER TABLE source ADD COLUMN check_interval_seconds INTEGER NOT NULL DEFAULT 0;
"""

# v1.6 / v6：来源检查历史。`source` 表只留"最近一次"，想看"过去一周失败过几次"就得有流水；
# 新表只增不改，老库升级后为空，界面照常工作。
_MIGRATION_6 = """
CREATE TABLE IF NOT EXISTS source_check (
    id         INTEGER PRIMARY KEY,
    source_id  TEXT NOT NULL,
    status     TEXT NOT NULL,
    found      INTEGER NOT NULL DEFAULT 0,
    new_count  INTEGER NOT NULL DEFAULT 0,
    note       TEXT,
    error      TEXT,
    auto       INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_check_source ON source_check(source_id, checked_at);
CREATE INDEX IF NOT EXISTS idx_source_check_time ON source_check(checked_at);
"""

# 集级账本：把一个成片文件里的每一集拆成一条记录。
#
# 为什么需要：`have_upto=15` 只说"追到第 15 集"，不说明 1–15 是否真在同一个文件里、
# 中间有没有缺号。有了账本，"缺第 7 集"才是可执行的事实，合并也才能只替换缺的那段。
#
# 不挂外键：清单（watchlist.json）与 asset 表的同步有时序差，实测有 1 条清单 id 在
# asset 里还没有；挂外键会让这一条的账本写不进去。
_MIGRATION_7 = """
CREATE TABLE IF NOT EXISTS episode (
    id         INTEGER PRIMARY KEY,
    asset_id   TEXT NOT NULL,
    file_path  TEXT,
    episode_no INTEGER NOT NULL,
    start_sec  REAL,
    end_sec    REAL,
    duration   REAL,
    source     TEXT NOT NULL DEFAULT 'merge',
    verified   INTEGER NOT NULL DEFAULT 0,
    note       TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_episode_asset_no ON episode(asset_id, episode_no);
CREATE INDEX IF NOT EXISTS idx_episode_asset ON episode(asset_id);
"""

MIGRATIONS: tuple[tuple[int, str], ...] = ((1, _MIGRATION_1), (2, _MIGRATION_2),
                                          (3, _MIGRATION_3), (4, _MIGRATION_4),
                                          (5, _MIGRATION_5), (6, _MIGRATION_6),
                                          (7, _MIGRATION_7))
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
        checksum_algorithm=COALESCE(excluded.checksum_algorithm, file_record.checksum_algorithm),
        checksum=COALESCE(excluded.checksum, file_record.checksum),
        duration=COALESCE(excluded.duration, file_record.duration),
        width=COALESCE(excluded.width, file_record.width),
        height=COALESCE(excluded.height, file_record.height),
        file_status=excluded.file_status, last_verified_at=excluded.last_verified_at,
        updated_at=excluded.updated_at
"""


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def connect(path: Optional[Path] = None, same_thread_only: bool = True) -> sqlite3.Connection:
    """打开（必要时创建）索引库。调用方负责 close()。

    `same_thread_only=False` 只给 `engine/tasks.py` 这类自己带锁的记录器用——
    它们会在多个工作线程里写同一条记录，靠自己的 RLock 串行化，连接必须允许跨线程。

    这里是**唯一**的库连接入口，所以守门放在这里：`dbguard.guard()` 不通过会抛
    `DbGuardError`，调用方拿不到连接，也就不可能"顺手"写进真实库。
    """
    target = Path(path or DB_PATH)
    dbguard.guard(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=BUSY_TIMEOUT_MS / 1000.0,
                           check_same_thread=same_thread_only)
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
                 "task", "task_event", "file_operation", "activity_log", "managed_file",
                 "source_check", "schema_migrations"):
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
                       last_check_at, last_error, last_note, meta_json,
                       check_interval_seconds, created_at, updated_at)
    VALUES (:id, :adapter_id, :name, :config_json, :enabled, :status,
            :last_check_at, :last_error, :last_note, :meta_json,
            :check_interval_seconds, :created_at, :updated_at)
    ON CONFLICT(id) DO UPDATE SET
        adapter_id=excluded.adapter_id, name=excluded.name, config_json=excluded.config_json,
        enabled=excluded.enabled, status=excluded.status,
        last_check_at=COALESCE(excluded.last_check_at, source.last_check_at),
        last_error=excluded.last_error, last_note=excluded.last_note,
        meta_json=excluded.meta_json,
        check_interval_seconds=excluded.check_interval_seconds,
        updated_at=excluded.updated_at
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
        "check_interval_seconds": _as_interval(row.get("check_interval_seconds")),
        "created_at": row.get("created_at") or ts,
        "updated_at": ts,
    }


def _as_interval(value) -> int:
    """间隔必须是 >=0 的整数秒；非法值一律按 0（不单独检查）处理，不抛给调用方。"""
    try:
        got = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return got if got > 0 else 0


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
                        error: str = "", note: str = "", found: int = 0,
                        new_count: int = 0, auto: bool = False) -> int:
    """记一次检查结果：更新 `source` 上的"最近一次"，同时在 `source_check` 留一条流水。

    流水只增不删（要看历史就得有它）；老库升级后这张表是空的，不影响任何既有逻辑。
    """
    ts = now_text()
    with conn:
        cur = conn.execute(
            "UPDATE source SET status=?, last_check_at=?, last_error=?, last_note=?, updated_at=? "
            "WHERE id=?",
            (status or "unknown", ts, error or "", note or "", ts, source_id),
        )
        conn.execute(
            "INSERT INTO source_check(source_id, status, found, new_count, note, error, auto, "
            "checked_at) VALUES (?,?,?,?,?,?,?,?)",
            (source_id, status or "unknown", int(found or 0), int(new_count or 0),
             note or "", error or "", 1 if auto else 0, ts),
        )
    return cur.rowcount


def list_source_checks(conn: sqlite3.Connection, source_id: str = "",
                       limit: int = 200) -> list[dict]:
    """检查流水，按时间倒序。source_id 为空时返回全部来源。"""
    sql = ("SELECT c.*, s.name AS source_name FROM source_check c "
           "LEFT JOIN source s ON s.id = c.source_id")
    params: list = []
    if source_id:
        sql += " WHERE c.source_id=?"
        params.append(source_id)
    sql += " ORDER BY c.checked_at DESC, c.id DESC LIMIT ?"
    params.append(int(limit))
    return [dict(r) for r in conn.execute(sql, params)]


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


# ==========================================================================
# P4：任务 / 任务事件 / 文件操作 / 活动日志
# ==========================================================================
_TASK_INSERT = """
    INSERT INTO task(id, task_type, parent_id, item_id, asset_id, source_id,
                     discovered_item_id, title, status, status_note, target_path, temp_path,
                     progress, downloaded_bytes, total_bytes, retry_count, max_retries,
                     cancel_requested, error_code, error_message,
                     created_at, started_at, completed_at, updated_at)
    VALUES (:id, :task_type, :parent_id, :item_id, :asset_id, :source_id,
            :discovered_item_id, :title, :status, :status_note, :target_path, :temp_path,
            :progress, :downloaded_bytes, :total_bytes, :retry_count, :max_retries,
            :cancel_requested, :error_code, :error_message,
            :created_at, :started_at, :completed_at, :updated_at)
"""

_TASK_UPDATABLE = ("status", "status_note", "target_path", "temp_path", "progress",
                   "downloaded_bytes", "total_bytes", "retry_count", "max_retries",
                   "cancel_requested", "error_code", "error_message", "started_at",
                   "completed_at", "item_id", "asset_id", "source_id", "discovered_item_id",
                   "title", "parent_id")


def _task_params(row: dict, ts: str) -> dict:
    return {
        "id": str(row["id"]),
        "task_type": str(row.get("task_type") or "run"),
        "parent_id": row.get("parent_id"),
        "item_id": row.get("item_id"),
        "asset_id": row.get("asset_id"),
        "source_id": row.get("source_id"),
        "discovered_item_id": row.get("discovered_item_id"),
        "title": str(row.get("title") or ""),
        "status": str(row.get("status") or "PENDING"),
        "status_note": row.get("status_note") or "",
        "target_path": row.get("target_path"),
        "temp_path": row.get("temp_path"),
        "progress": float(row.get("progress") or 0.0),
        "downloaded_bytes": int(row.get("downloaded_bytes") or 0),
        "total_bytes": row.get("total_bytes"),
        "retry_count": int(row.get("retry_count") or 0),
        "max_retries": int(row.get("max_retries") or 3),
        "cancel_requested": 1 if row.get("cancel_requested") else 0,
        "error_code": row.get("error_code"),
        "error_message": row.get("error_message"),
        "created_at": row.get("created_at") or ts,
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
        "updated_at": ts,
    }


def insert_task(conn: sqlite3.Connection, row: dict) -> None:
    with conn:
        conn.execute(_TASK_INSERT, _task_params(row, now_text()))


def update_task(conn: sqlite3.Connection, task_id: str, **fields) -> int:
    """局部更新任务。只认白名单字段，拼 SQL 时列名不来自外部输入。"""
    sets = [(k, v) for k, v in fields.items() if k in _TASK_UPDATABLE]
    if not sets:
        return 0
    sql = "UPDATE task SET " + ", ".join(f"{k}=?" for k, _ in sets) + ", updated_at=? WHERE id=?"
    params = [v for _, v in sets] + [now_text(), task_id]
    with conn:
        cur = conn.execute(sql, params)
    return cur.rowcount


def get_task(conn: sqlite3.Connection, task_id: str) -> Optional[dict]:
    row = conn.execute("SELECT * FROM task WHERE id=?", (task_id,)).fetchone()
    return dict(row) if row else None


def list_tasks(conn: sqlite3.Connection, statuses: Optional[Iterable[str]] = None,
               item_id: str = "", parent_id: Optional[str] = None,
               limit: int = 200, task_type: str = "") -> list[dict]:
    sql = "SELECT * FROM task"
    where: list[str] = []
    params: list = []
    if statuses:
        marks = ",".join("?" for _ in statuses)
        where.append(f"status IN ({marks})")
        params.extend(statuses)
    if item_id:
        where.append("item_id=?")
        params.append(item_id)
    if parent_id is not None:
        where.append("parent_id IS ?")
        params.append(parent_id)
    if task_type:
        where.append("task_type=?")
        params.append(task_type)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC, id DESC"
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    return [dict(r) for r in conn.execute(sql, params)]


def open_tasks(conn: sqlite3.Connection) -> list[dict]:
    """没收尾的任务——启动对账要扫这一批。"""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM task WHERE status NOT IN ('COMPLETED','FAILED','CANCELLED') "
        "ORDER BY created_at DESC")]


def count_tasks_by_status(conn: sqlite3.Connection) -> dict:
    return {row[0]: int(row[1]) for row in
            conn.execute("SELECT status, COUNT(*) FROM task GROUP BY status")}


def running_tasks(conn: sqlite3.Connection, item_id: str = "") -> list[dict]:
    """正在跑（含等待重试）的任务：用来判"同一条目不许并行"。"""
    sql = ("SELECT * FROM task WHERE status IN ('PENDING','PREPARING','DOWNLOADING',"
           "'VERIFYING','ORGANIZING','RETRY_WAIT')")
    params: list = []
    if item_id:
        sql += " AND item_id=?"
        params.append(item_id)
    return [dict(r) for r in conn.execute(sql, params)]


def request_task_cancel(conn: sqlite3.Connection, task_id: str) -> int:
    """只置标记。真正停下由执行器在下一条目边界看到标记后自己走到 CANCELLED。"""
    with conn:
        cur = conn.execute("UPDATE task SET cancel_requested=1, updated_at=? WHERE id=?",
                           (now_text(), task_id))
    return cur.rowcount


def cancel_requested(conn: sqlite3.Connection, task_id: str) -> bool:
    row = conn.execute("SELECT cancel_requested FROM task WHERE id=?", (task_id,)).fetchone()
    return bool(row and row[0])


def _event_id(task_id: str, seq: int) -> str:
    """事件主键：拿整个 task_id 的短哈希，不再只取后 8 位。

    任务号形如 `item-20261229-030235-0127`，后 8 位只有「分秒 + 序号」，
    03:02:35 和 13:02:35 这种不同小时的任务会算出同一个事件 id，插第二条就撞
    `UNIQUE constraint failed: task_event.id`（日志里那行「⚠ 任务记录失败（event）」）。
    哈希整串就不可能撞，且长度固定、可读性不受影响。
    """
    digest = hashlib.sha1(str(task_id).encode("utf-8")).hexdigest()[:10]
    return f"ev-{digest}-{int(seq):04d}"


def append_task_event(conn: sqlite3.Connection, task_id: str, event_type: str,
                      message: str = "", old_status: Optional[str] = None,
                      new_status: Optional[str] = None,
                      details: Optional[dict] = None) -> dict:
    """追加一条事件。seq 在同一事务里取 MAX+1，避免并发重复。"""
    ts = now_text()
    details_json = json.dumps(details, ensure_ascii=False) if details else None
    with conn:
        row = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM task_event WHERE task_id=?",
                           (task_id,)).fetchone()
        seq = int(row[0] or 0) + 1
        event_id = _event_id(task_id, seq)
        conn.execute(
            "INSERT INTO task_event(id, task_id, seq, event_type, old_status, new_status, "
            "message, details_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (event_id, task_id, seq, event_type, old_status, new_status, message,
             details_json, ts),
        )
    return {"id": event_id, "task_id": task_id, "seq": seq, "event_type": event_type,
            "old_status": old_status, "new_status": new_status, "message": message,
            "details_json": details_json, "created_at": ts}


def list_task_events(conn: sqlite3.Connection, task_id: str,
                     limit: int = 0) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM task_event WHERE task_id=? ORDER BY seq", (task_id,))
    out = [dict(r) for r in rows]
    return out[-limit:] if limit else out


# ---------------------------------------------------------------- 文件操作
_FILEOP_INSERT = """
    INSERT INTO file_operation(id, task_id, operation_type, source_path, target_path,
                               temp_path, status, checksum, expected_bytes, error_message,
                               created_at, updated_at)
    VALUES (:id, :task_id, :operation_type, :source_path, :target_path,
            :temp_path, :status, :checksum, :expected_bytes, :error_message,
            :created_at, :updated_at)
"""

_FILEOP_UPDATABLE = ("task_id", "operation_type", "source_path", "target_path", "temp_path",
                     "status", "checksum", "expected_bytes", "error_message")


def insert_file_operation(conn: sqlite3.Connection, row: dict) -> str:
    ts = now_text()
    op_id = str(row.get("id") or f"op-{int(time.time() * 1000)}-{os.getpid()}")
    params = {
        "id": op_id,
        "task_id": row.get("task_id"),
        "operation_type": str(row.get("operation_type") or "replace"),
        "source_path": row.get("source_path"),
        "target_path": row.get("target_path"),
        "temp_path": row.get("temp_path"),
        "status": str(row.get("status") or "PLANNED"),
        "checksum": row.get("checksum"),
        "expected_bytes": row.get("expected_bytes"),
        "error_message": row.get("error_message"),
        "created_at": row.get("created_at") or ts,
        "updated_at": ts,
    }
    with conn:
        conn.execute(_FILEOP_INSERT, params)
    return op_id


def update_file_operation(conn: sqlite3.Connection, op_id: str, **fields) -> int:
    sets = [(k, v) for k, v in fields.items() if k in _FILEOP_UPDATABLE]
    if not sets:
        return 0
    sql = ("UPDATE file_operation SET " + ", ".join(f"{k}=?" for k, _ in sets)
           + ", updated_at=? WHERE id=?")
    params = [v for _, v in sets] + [now_text(), op_id]
    with conn:
        cur = conn.execute(sql, params)
    return cur.rowcount


def get_file_operation(conn: sqlite3.Connection, op_id: str) -> Optional[dict]:
    row = conn.execute("SELECT * FROM file_operation WHERE id=?", (op_id,)).fetchone()
    return dict(row) if row else None


def list_file_operations(conn: sqlite3.Connection, statuses: Optional[Iterable[str]] = None,
                         limit: int = 200) -> list[dict]:
    sql = "SELECT * FROM file_operation"
    params: list = []
    if statuses:
        marks = ",".join("?" for _ in statuses)
        sql += f" WHERE status IN ({marks})"
        params.extend(statuses)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    return [dict(r) for r in conn.execute(sql, params)]


def open_file_operations(conn: sqlite3.Connection) -> list[dict]:
    """没收尾的文件操作：启动对账看这批。"""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM file_operation WHERE status IN ('PLANNED','IN_PROGRESS',"
        "'TARGET_VERIFIED') ORDER BY created_at")]


# ---------------------------------------------------------------- 活动日志
def append_activity(conn: sqlite3.Connection, level: str, event_type: str, message: str,
                    object_type: Optional[str] = None, object_id: Optional[str] = None,
                    details: Optional[dict] = None) -> int:
    details_json = json.dumps(details, ensure_ascii=False) if details else None
    with conn:
        cur = conn.execute(
            "INSERT INTO activity_log(level, event_type, object_type, object_id, message, "
            "details_json, created_at) VALUES (?,?,?,?,?,?,?)",
            (str(level or "info"), str(event_type or "event"), object_type, object_id,
             str(message or ""), details_json, now_text()),
        )
    return int(cur.lastrowid or 0)


def list_activity(conn: sqlite3.Connection, limit: int = 200, level: str = "",
                  object_type: str = "", object_id: str = "", event_type: str = "",
                  keyword: str = "") -> list[dict]:
    sql = "SELECT * FROM activity_log"
    where: list[str] = []
    params: list = []
    if level:
        where.append("level=?")
        params.append(level)
    if object_type:
        where.append("object_type=?")
        params.append(object_type)
    if object_id:
        where.append("object_id=?")
        params.append(object_id)
    if event_type:
        where.append("event_type=?")
        params.append(event_type)
    if keyword:
        where.append("message LIKE ?")
        params.append(f"%{keyword}%")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    return [dict(r) for r in conn.execute(sql, params)]


def activity_types(conn: sqlite3.Connection) -> list[str]:
    """库里出现过的活动类型，给界面的筛选下拉用。"""
    return [str(r[0]) for r in conn.execute(
        "SELECT DISTINCT event_type FROM activity_log "
        "WHERE event_type IS NOT NULL AND event_type<>'' ORDER BY event_type")]


def clear_activity(conn: sqlite3.Connection) -> int:
    """清空活动日志（只删这张表，不碰任何文件与其它表）。返回删除条数。"""
    with conn:
        cur = conn.execute("DELETE FROM activity_log")
    return int(cur.rowcount or 0)


# ---------------------------------------------------------------- 受管文件清单（P5）

MANAGED_KINDS = ("output", "material", "temp")


def mark_managed(conn: sqlite3.Connection, file_path, kind: str = "output",
                 item_id: str = "", origin: str = "", size_bytes: Optional[int] = None) -> str:
    """登记一个受管文件（本程序写出或认领的）。已登记则刷新 last_seen_at。"""
    path = str(file_path)
    key = norm_key(path)
    ts = now_text()
    kind = kind if kind in MANAGED_KINDS else "output"
    with conn:
        conn.execute(
            "INSERT INTO managed_file(path_key, file_path, kind, item_id, origin, size_bytes,"
            " first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(path_key) DO UPDATE SET file_path=excluded.file_path, "
            "kind=excluded.kind, item_id=COALESCE(excluded.item_id, managed_file.item_id), "
            "origin=COALESCE(excluded.origin, managed_file.origin), "
            "size_bytes=COALESCE(excluded.size_bytes, managed_file.size_bytes), "
            "last_seen_at=excluded.last_seen_at",
            (key, path, kind, item_id or None, origin or None, size_bytes, ts, ts),
        )
    return key


def get_managed(conn: sqlite3.Connection, file_path) -> Optional[dict]:
    row = conn.execute("SELECT * FROM managed_file WHERE path_key=?",
                       (norm_key(file_path),)).fetchone()
    return dict(row) if row else None


def is_managed(conn: sqlite3.Connection, file_path) -> bool:
    return get_managed(conn, file_path) is not None


def unmark_managed(conn: sqlite3.Connection, file_path) -> int:
    with conn:
        cur = conn.execute("DELETE FROM managed_file WHERE path_key=?", (norm_key(file_path),))
    return cur.rowcount


def list_managed(conn: sqlite3.Connection, kind: str = "", item_id: str = "",
                 limit: int = 0) -> list[dict]:
    sql = "SELECT * FROM managed_file"
    where: list[str] = []
    params: list = []
    if kind:
        where.append("kind=?")
        params.append(kind)
    if item_id:
        where.append("item_id=?")
        params.append(item_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY last_seen_at DESC"
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    return [dict(r) for r in conn.execute(sql, params)]


def count_managed(conn: sqlite3.Connection) -> dict:
    out = {}
    for row in conn.execute("SELECT kind, COUNT(*) FROM managed_file GROUP BY kind"):
        out[str(row[0])] = int(row[1])
    return out
