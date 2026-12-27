# -*- coding: utf-8 -*-
"""活动日志：筛选 / 导出 / 清空（v1.6 第 3 项）。全部在临时索引库里做。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import storage.database as db  # noqa: E402
from engine import activity as act  # noqa: E402

fails = []
total = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global total
    total += 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


work = Path(tempfile.mkdtemp(prefix="omiyra-activity-"))
dbp = work / "library.db"
conn = db.open_db(dbp)

for i, (level, etype, msg) in enumerate([
    ("info", "scan", "扫描成片库：新增 3 个文件"),
    ("warn", "fileop_reconcile", "NEEDS_RECOVERY：a-1.mp4 — 临时文件与目标同时存在"),
    ("error", "download", "下载失败：连接超时"),
    ("info", "source_check", "自动检查「柚子短剧」恢复正常（取到 1 条）"),
    ("info", "backup", "备份索引库 2.1 MB"),
]):
    db.append_activity(conn, level, etype, msg, object_type="demo", object_id=f"d{i}")

# --- 筛选 ---
check("全部 5 条", len(db.list_activity(conn, limit=100)) == 5)
check("按级别 info", len(db.list_activity(conn, limit=100, level="info")) == 3)
check("按级别 error", len(db.list_activity(conn, limit=100, level="error")) == 1)
check("按类型 scan", len(db.list_activity(conn, limit=100, event_type="scan")) == 1)
check("级别+类型同时用（无交集 → 0）",
      len(db.list_activity(conn, limit=100, level="error", event_type="scan")) == 0)
check("关键词命中 1 条（超时）",
      len(db.list_activity(conn, limit=100, keyword="超时")) == 1)
check("关键词大小写不敏感", len(db.list_activity(conn, limit=100, keyword="needs_recovery")) == 1)
check("关键词+级别", len(db.list_activity(conn, limit=100, level="warn", keyword="a-1")) == 1)
check("无筛选等于旧行为（最近 limit 条）",
      len(db.list_activity(conn, limit=2)) == 2)
types = db.activity_types(conn)
check("类型列表去重有序", types == sorted(set(types)) and "download" in types, str(types))

# --- 导出 ---
rows = db.list_activity(conn, limit=100)
text = act.to_text(rows, "测试导出")
check("导出文本有表头", "时间" in text and "级别" in text and "内容" in text)
check("导出文本行数对得上", text.count("\n") >= len(rows) + 1, str(text.count("\n")))
check("导出文本带条数尾注", f"共 {len(rows)} 条" in text)

out = work / "sub" / act.default_name()
info = act.export_text(rows, out)
check("导出落盘成功", Path(info["path"]).exists() and info["count"] == len(rows))
raw = Path(info["path"]).read_bytes()
check("UTF-8 带 BOM（Excel 不乱码）", raw.startswith(b"\xef\xbb\xbf"))
check("导出的换行被压平（一条一行）", raw.decode("utf-8-sig").count("\n") == len(rows) + 4,
      str(raw.decode("utf-8-sig").count("\n")))

one = act.export_text([rows[0]], work / "one.txt")
check("单条也能导出", one["count"] == 1 and Path(one["path"]).exists())
check("空列表导出不炸", act.export_text([], work / "empty.txt")["count"] == 0)

# --- 清空 ---
n = db.clear_activity(conn)
check("清空返回删除条数", n == 5, str(n))
check("清空后为空", db.list_activity(conn, limit=100) == [])
new_id = db.append_activity(conn, "info", "activity_cleared", "活动日志已清空")
check("清空后可继续写（id 从 1 重新开始也合法）",
      new_id >= 1 and len(db.list_activity(conn, limit=10)) == 1, str(new_id))
check("清空只影响活动表（表结构还在）", db.table_counts(conn).get("activity_log") == 1,
      str(db.table_counts(conn).get("activity_log")))

conn.close()
print()
print(f"共 {total} 项，失败 {len(fails)} 项")
if fails:
    print("失败项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
