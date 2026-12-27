"""U1 总览页的数据聚合验证（`engine/overview.py`）。

跑法：
    python tests\\test_ui_overview.py

原则：
- 库一律用 %TEMP% 下的临时文件，不碰真实 library.db；
- 只验"数字口径"与"库没初始化时不炸"，不验界面（界面契约在 .work\\test_u1_ui.py）；
- 每条断言都对着自己插进去的数据算，不猜。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import overview as ov                          # noqa: E402
from storage import database as db                         # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_u1_"))
DBP = TMP / "u1.db"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


def seed(conn) -> None:
    ts = "2026-12-27T10:00:00"
    with conn:
        # 3 个资产，其中第 3 个是后入库的
        for i, (title, created) in enumerate((("剧A", "2026-12-20T09:00:00"),
                                               ("剧B", "2026-12-22T09:00:00"),
                                               ("剧C", "2026-12-26T09:00:00"))):
            conn.execute(
                "INSERT INTO asset(id, title, season, have_upto, enabled, status, "
                "created_at, updated_at) VALUES (?,?,1,?,1,'active',?,?)",
                (f"a{i}", title, 10 + i, created, ts))
        # 4 个文件：3 个 OK（共 300 MB），1 个 MISSING
        for i, (aid, status, size) in enumerate((("a0", "OK", 100 * 1024 * 1024),
                                                 ("a0", "OK", 100 * 1024 * 1024),
                                                 ("a1", "OK", 100 * 1024 * 1024),
                                                 ("a2", "MISSING", 50 * 1024 * 1024))):
            conn.execute(
                "INSERT INTO file_record(id, asset_id, file_path, path_key, filename, "
                "extension, size_bytes, file_status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"f{i}", aid, f"D:/v/{i}.mp4", f"d:/v/{i}.mp4", f"{i}.mp4", "mp4",
                 size, status, ts, ts))
        # 任务：2 个进行中、1 个等待、1 个失败、3 个完成
        rows = (("t1", "DOWNLOADING"), ("t2", "ORGANIZING"), ("t3", "RETRY_WAIT"),
                ("t4", "FAILED"), ("t5", "COMPLETED"), ("t6", "COMPLETED"),
                ("t7", "COMPLETED"))
        for tid, status in rows:
            conn.execute(
                "INSERT INTO task(id, task_type, title, status, progress, created_at, "
                "updated_at) VALUES (?,?,?,?,0,?,?)",
                (tid, "item", "剧A", status, ts, ts))
        # 活动日志 5 条（最新的是最后插的）
        for i in range(5):
            conn.execute(
                "INSERT INTO activity_log(level, event_type, message, created_at) "
                "VALUES (?,?,?,?)", ("info", "check", f"event{i}", f"2026-12-27T10:0{i}:00"))
        # 两个来源：一个启用且检查过，一个停用没检查过
        conn.execute(
            "INSERT INTO source(id, adapter_id, name, enabled, status, last_check_at, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("s1", "youzi", "柚子短剧", 1, "ok", "2026-12-27T09:30:00", ts, ts))
        conn.execute(
            "INSERT INTO source(id, adapter_id, name, enabled, status, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("s2", "telegram", "旧频道", 0, "unknown", ts, ts))


def main() -> int:
    conn = db.open_db(DBP)
    seed(conn)

    lib = ov.library_summary(conn)
    check("A1 资产数 = 3", lib["assets"] == 3, str(lib["assets"]))
    check("A2 文件数 = 4", lib["files"] == 4, str(lib["files"]))
    check("A3 缺失 = 1（只认 file_status=MISSING）", lib["missing"] == 1, str(lib["missing"]))
    check("A4 占用字节 = 350 MB（MISSING 也算在文件里）",
          lib["bytes"] == 350 * 1024 * 1024, ov.human_bytes(lib["bytes"]))

    tasks = ov.task_summary(conn)
    check("B1 正在执行 = 2", tasks["running"] == 2, str(tasks))
    check("B2 等待处理 = 1", tasks["waiting"] == 1, str(tasks))
    check("B3 失败待处理 = 1", tasks["failed"] == 1, str(tasks))
    check("B4 总计 = 7、完成 = 3", tasks["total"] == 7 and tasks["completed"] == 3,
          str(tasks))

    recent = ov.recent_assets(conn, limit=2)
    check("C1 最近入库倒序、限量生效",
          len(recent) == 2 and recent[0]["title"] == "剧C", str([r["title"] for r in recent]))
    check("C2 带出该资产的文件数", recent[0]["files"] == 1, str(recent[0].get("files")))

    acts = ov.recent_activity(conn, limit=3)
    check("D1 活动取最新 3 条且是倒序",
          len(acts) == 3 and acts[0]["message"] == "event4",
          str([a["message"] for a in acts]))

    srcs = ov.source_rows(conn)
    check("E1 两个来源、启用的排前面", len(srcs) == 2 and srcs[0]["id"] == "s1",
          str([s["name"] for s in srcs]))
    check("E2 没检查过的不编时间", srcs[1]["last_check_at"] == "", str(srcs[1]))
    check("E3 检查时间原样保留", srcs[0]["last_check_at"].startswith("2026-12-27T09:30"),
          srcs[0]["last_check_at"])

    cfg = {"items": [{"id": "1", "enabled": True}, {"id": "2", "enabled": False},
                     {"id": "3", "enabled": True, "auto_merge": False}],
           "rules": [{"id": "r1"}, {"id": "r2", "enabled": False}]}
    wl = ov.watchlist_summary(cfg)
    check("F1 清单 3 条、启用 2 条、自动合并 1 条",
          wl == {"total": 3, "enabled": 2, "auto_merge": 1}, str(wl))
    rules = ov.rules_summary(cfg)
    check("F2 规则 2 条、启用 1 条", rules == {"total": 2, "enabled": 1}, str(rules))

    # 空库：不炸，全是 0
    EMPTY = TMP / "empty.db"
    conn2 = db.open_db(EMPTY)
    full = ov.summarize(conn2, {})
    check("G1 空库不抛异常且各计数为 0",
          full["library"]["assets"] == 0 and full["tasks"]["total"] == 0
          and full["activity"] == [] and full["sources"] == [], str(full["library"]))
    check("G2 空配置的清单/规则都是 0",
          full["watchlist"]["total"] == 0 and full["rules"]["total"] == 0)

    # 表都没建的库：仍然不炸（旧库/半初始化）
    BARE = TMP / "bare.db"
    import sqlite3
    bare = sqlite3.connect(BARE)
    bare_sum = ov.summarize(bare, {})
    check("G3 一张表都没有时返回空结构",
          bare_sum["library"]["files"] == 0 and bare_sum["sources"] == []
          and bare_sum["recent_assets"] == [])
    bare.close()

    check("H1 human_bytes 口径", ov.human_bytes(0) == "0 B"
          and ov.human_bytes(1536).endswith("KB")
          and ov.human_bytes(350 * 1024 * 1024) == "350.0 MB",
          f"{ov.human_bytes(0)} / {ov.human_bytes(1536)} / "
          f"{ov.human_bytes(350 * 1024 * 1024)}")

    conn.close()
    conn2.close()

    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n共 {len(RESULTS)} 项，失败 {len(failed)} 项")
    if failed:
        print("失败：" + "、".join(failed))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
