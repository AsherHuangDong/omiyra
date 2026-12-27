"""U2 来源级周期检查的口径测试：schema v5 迁移 + 到期判定纯函数。

跑法：python tests\test_ui_sources_due.py
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import sources_due as due  # noqa: E402
from storage import database as db  # noqa: E402

PASS, FAIL = [], []
NOW = datetime(2026, 12, 27, 12, 0, 0)


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))


def row(**kw) -> dict:
    base = {"id": "s1", "name": "测试源", "enabled": 1, "status": "ready",
            "last_check_at": None, "check_interval_seconds": 0}
    base.update(kw)
    return base


def main() -> int:
    # ── A. schema v5
    with tempfile.TemporaryDirectory() as tmp:
        conn = db.open_db(Path(tmp) / "a.db")
        check(f"A1 新库版本 = {db.SCHEMA_VERSION}", db.schema_version(conn) == db.SCHEMA_VERSION, str(db.schema_version(conn)))
        cols = {r[1] for r in conn.execute("PRAGMA table_info(source)")}
        check("A2 source 有 check_interval_seconds", "check_interval_seconds" in cols)
        conn.close()

    # 老库（v4，没有这一列）升级后要补列且默认 0
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "old.db"
        raw = sqlite3.connect(path)
        raw.executescript("""
            CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT, note TEXT);
            CREATE TABLE source (
                id TEXT PRIMARY KEY, adapter_id TEXT NOT NULL, name TEXT NOT NULL,
                config_json TEXT, enabled INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'unknown', last_check_at TEXT,
                last_error TEXT, last_note TEXT, meta_json TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO schema_migrations VALUES (1,'2026-01-01','m1'),(2,'2026-01-01','m2'),
                                                 (3,'2026-01-01','m3'),(4,'2026-01-01','m4');
            INSERT INTO source(id,adapter_id,name,enabled,status,created_at,updated_at)
            VALUES ('old1','youzi','老来源',1,'ready','2026-01-01','2026-01-01');
        """)
        raw.commit()
        raw.close()
        conn = db.open_db(path)
        got = conn.execute("SELECT check_interval_seconds FROM source WHERE id='old1'").fetchone()[0]
        check("A3 v4 老库升级后默认间隔 0（行为不变）", got == 0, str(got))
        check(f"A4 升级后版本 = {db.SCHEMA_VERSION}", db.schema_version(conn) == db.SCHEMA_VERSION)
        conn.close()

    # ── B. upsert 写入与回读
    with tempfile.TemporaryDirectory() as tmp:
        conn = db.open_db(Path(tmp) / "b.db")
        db.upsert_source(conn, {"id": "s1", "adapter_id": "youzi", "name": "柚子",
                                "config_json": "{}", "enabled": True,
                                "check_interval_seconds": 1800})
        got = db.get_source(conn, "s1")
        check("B1 新来源写入 1800 秒", got.get("check_interval_seconds") == 1800,
              str(got.get("check_interval_seconds")))
        db.upsert_source(conn, {"id": "s1", "adapter_id": "youzi", "name": "柚子",
                                "config_json": "{}", "enabled": True,
                                "check_interval_seconds": 3600})
        got = db.get_source(conn, "s1")
        check("B2 编辑来源能改间隔", got.get("check_interval_seconds") == 3600,
              str(got.get("check_interval_seconds")))
        db.upsert_source(conn, {"id": "s2", "adapter_id": "youzi", "name": "坏值",
                                "config_json": "{}", "check_interval_seconds": "abc"})
        check("B3 非法间隔按 0 落库",
              db.get_source(conn, "s2").get("check_interval_seconds") == 0)
        db.upsert_source(conn, {"id": "s3", "adapter_id": "youzi", "name": "负数",
                                "config_json": "{}", "check_interval_seconds": -60})
        check("B4 负数间隔按 0 落库",
              db.get_source(conn, "s3").get("check_interval_seconds") == 0)
        check("B5 编辑不动上次检查时间",
              db.get_source(conn, "s1").get("last_check_at") is None)
        conn.close()

    # ── C. 到期判定
    last = (NOW - timedelta(minutes=10)).strftime(due.TS_FORMAT)
    check("C1 间隔 0 永不到期", not due.is_due(row(check_interval_seconds=0), NOW))
    check("C2 停用的不到期",
          not due.is_due(row(check_interval_seconds=1800, enabled=0, last_check_at=last), NOW))
    check("C3 没检查过的启用来源立即到期",
          due.is_due(row(check_interval_seconds=1800, last_check_at=None), NOW))
    check("C4 间隔内不到期",
          not due.is_due(row(check_interval_seconds=3600, last_check_at=last), NOW))
    check("C5 超过间隔到期",
          due.is_due(row(check_interval_seconds=600, last_check_at=last), NOW))
    check("C6 失败也按间隔重试",
          due.is_due(row(check_interval_seconds=600, status="error", last_check_at=last), NOW))
    check("C7 恰好到点算到期",
          due.is_due(row(check_interval_seconds=600,
                         last_check_at=(NOW - timedelta(minutes=10)).strftime(due.TS_FORMAT)), NOW))
    check("C8 解析不了的时间不噪到期（当没跑过）",
          due.is_due(row(check_interval_seconds=600, last_check_at="看不清"), NOW))

    # ── D. 排序与批量
    rows = [
        row(id="a", check_interval_seconds=600, last_check_at=(NOW - timedelta(minutes=30)).strftime(due.TS_FORMAT)),
        row(id="b", check_interval_seconds=600, last_check_at=(NOW - timedelta(minutes=20)).strftime(due.TS_FORMAT)),
        row(id="c", check_interval_seconds=0, last_check_at=last),
        row(id="d", check_interval_seconds=1800, last_check_at=None),
        row(id="e", check_interval_seconds=600, enabled=0, last_check_at=last),
    ]
    picked = due.due_sources(rows, NOW)
    ids = [r["id"] for r in picked]
    check("D1 只挑到期且启用的", set(ids) == {"a", "b", "d"}, str(ids))
    # 没跑过的排最前（否则新加的来源永远轮不到），然后按"最久没查"从旧到新
    check("D2 没跑过的排最前", ids[0] == "d", str(ids))
    check("D3 其余按最久没查排序", ids[1:] == ["a", "b"], str(ids))

    # ── E. 文案
    check("E1 间隔 0 → 不单独检查", due.interval_text(0) == "不单独检查", due.interval_text(0))
    check("E2 1800 → 每 30 分钟", due.interval_text(1800) == "每 30 分钟", due.interval_text(1800))
    check("E3 86400 → 每天", due.interval_text(86400) == "每天", due.interval_text(86400))
    check("E4 7200 → 每 2 小时", due.interval_text(7200) == "每 2 小时", due.interval_text(7200))
    check("E5 90 → 每 90 秒", due.interval_text(90) == "每 90 秒", due.interval_text(90))
    check("E6 间隔 0 的 next 是破折号", due.next_text(row(), NOW) == "—")
    check("E7 没跑过 → 待首次检查",
          due.next_text(row(check_interval_seconds=1800), NOW) == "待首次检查")
    check("E8 已到期 → 已到期",
          due.next_text(row(check_interval_seconds=600, last_check_at=last), NOW) == "已到期")
    check("E9 剩余分钟",
          due.next_text(row(check_interval_seconds=3600, last_check_at=last), NOW) == "50 分钟后",
          due.next_text(row(check_interval_seconds=3600, last_check_at=last), NOW))
    check("E10 剩余小时",
          due.next_text(row(check_interval_seconds=21600, last_check_at=last), NOW) == "5 小时后",
          due.next_text(row(check_interval_seconds=21600, last_check_at=last), NOW))
    check("E11 预设里有 0/15/30/60/6h/12h/24h",
          [v for v, _ in due.INTERVAL_CHOICES] == [0, 900, 1800, 3600, 21600, 43200, 86400])

    total = len(PASS) + len(FAIL)
    print(f"\n共 {total} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
