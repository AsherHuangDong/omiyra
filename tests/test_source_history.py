# -*- coding: utf-8 -*-
"""来源检查历史（v1.6 第 4 项，schema v6）：迁移、写入、查询。全部用临时库。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import storage.database as db  # noqa: E402

fails = []
total = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global total
    total += 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


work = Path(tempfile.mkdtemp(prefix="omiyra-srchist-"))
dbp = work / "library.db"
conn = db.open_db(dbp)

check("schema 版本是最新", db.schema_version(conn) == db.SCHEMA_VERSION,
      str(db.schema_version(conn)))
check("source_check 表存在", db.table_counts(conn).get("source_check") == 0,
      str(db.table_counts(conn)))

# --- 老库（v5）升级 ---
conn.execute("DROP TABLE source_check")
conn.execute("DROP TABLE IF EXISTS episode")
conn.execute("DELETE FROM schema_migrations WHERE version >= 6")
conn.commit()
check("退回 v5（模拟老库）", db.schema_version(conn) == 5, str(db.schema_version(conn)))
v = db.init_db(conn)
check("升级后回到最新", v == db.SCHEMA_VERSION, str(v))
check("升级后表建好了", db.table_counts(conn).get("source_check") == 0)
check("再 init 一次幂等", db.init_db(conn) == db.SCHEMA_VERSION)

# --- 造两个来源 ---
db.upsert_source(conn, {"id": "youzi", "adapter_id": "youzi", "name": "柚子短剧",
                        "config_json": "{}", "enabled": 1})
db.upsert_source(conn, {"id": "yeguo", "adapter_id": "yeguo", "name": "野果短剧",
                        "config_json": "{}", "enabled": 1})

# --- 写流水 ---
db.record_source_check(conn, "youzi", "ready", note="取到 1 条", found=1, new_count=1)
db.record_source_check(conn, "youzi", "error", error="连接超时", found=0, auto=True)
db.record_source_check(conn, "youzi", "ready", note="取到 3 条", found=3, new_count=2,
                       auto=True)
db.record_source_check(conn, "yeguo", "empty", note="没取到内容")

check("流水 4 条", db.table_counts(conn).get("source_check") == 4,
      str(db.table_counts(conn).get("source_check")))
rows = db.list_source_checks(conn, limit=100)
check("默认返回全部来源", len(rows) == 4, str(len(rows)))
check("按时间倒序（最后写的最前）", rows[0]["source_id"] == "yeguo", rows[0]["source_id"])
check("带出来源名", rows[0]["source_name"] == "野果短剧", str(rows[0].get("source_name")))

only = db.list_source_checks(conn, "youzi", limit=100)
check("按来源过滤", len(only) == 3 and all(r["source_id"] == "youzi" for r in only))
check("自动/手动都记下来了", sum(1 for r in only if r["auto"]) == 2,
      str([r["auto"] for r in only]))
check("自动那条是失败", any(r["status"] == "error" and r["auto"] for r in only))
check("new_count 落库", sum(r["new_count"] for r in only) == 3,
      str([r["new_count"] for r in only]))
check("found 落库", sum(r["found"] for r in only) == 4, str([r["found"] for r in only]))
check("error 文本保留", any("连接超时" in (r.get("error") or "") for r in only))

# --- source 表仍只留最近一次（与流水并存，不冲突）---
src = db.get_source(conn, "youzi")
check("source.status 被更新到最近一次", src["status"] == "ready", src["status"])
check("source.last_note 是最近一次的说明", src["last_note"] == "取到 3 条", src["last_note"])

# --- limit / 空来源 ---
check("limit 生效", len(db.list_source_checks(conn, limit=2)) == 2)
check("没检查过的来源返回空",
      db.list_source_checks(conn, "not-exist", limit=10) == [])

# --- 删来源后流水仍在（历史不该被删）---
db.delete_source(conn, "yeguo")
check("删来源不动流水", db.table_counts(conn).get("source_check") == 4,
      str(db.table_counts(conn).get("source_check")))
gone = db.list_source_checks(conn, "yeguo", limit=10)
check("删掉来源的流水仍能查到（名字为空）", len(gone) == 1 and not gone[0].get("source_name"),
      str(gone[0].get("source_name")))

# --- 真实库不受影响 ---
check("本测试只在临时库", str(dbp).startswith(str(work)))

conn.close()
print()
print(f"共 {total} 项，失败 {len(fails)} 项")
if fails:
    print("失败项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
