"""v1.14.0 统一失败口径 + 逐集对齐 + 就地修复的纯逻辑验证。

跑法：
    python tests\\test_status_aggregate.py

原则：
- 库一律用 %TEMP% 下的临时文件，不碰真实 library.db / watchlist.json；
- 每条断言都对着自己插进去的数据算，不猜；
- 只验"数字口径与文案"，界面接线在 tests\\test_list_filter_ui.py。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core                                  # noqa: E402
from engine import status as st                               # noqa: E402
from storage import database as db                            # noqa: E402
from storage import library as lib_media                      # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_v1140_"))
DBP = TMP / "v1140.db"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


def task(conn, tid: str, item_id: str, status: str, note: str = "") -> None:
    with conn:
        conn.execute(
            "INSERT INTO task(id, task_type, item_id, title, status, status_note, "
            "progress, created_at, updated_at) VALUES (?,?,?,?,?,?,0,?,?)",
            (tid, "item", item_id, f"条目 {item_id}", status, note,
             f"2026-12-28T19:0{len(tid) % 10}:00", "2026-12-28T19:10:00"))


def seed_tasks(conn) -> None:
    # 条目 1：三个源各失败一次，之后又有一条成功 —— 最近一条不是失败，所以不算失败
    task(conn, "t10", "1", "FAILED", "频道搜索失败：[tgsearch] 失败：打开会话存储失败: open bolt: timeout")
    task(conn, "t11", "1", "FAILED", "下载失败：超时")
    task(conn, "t12", "1", "NEEDS_ATTENTION", "合并失败：磁盘满")
    task(conn, "t13", "1", "COMPLETED", "已是最新")
    # 条目 2：最近一条仍是失败（同一条目两条失败只算一条）
    task(conn, "t20", "2", "FAILED", "频道搜索失败：[tgsearch] 失败：打开会话存储失败: open bolt: timeout")
    task(conn, "t21", "2", "NEEDS_RECOVERY", "文件校验未通过")
    # 条目 3：没有任何任务记录，只有 last_result 前缀（旧版本/手改清单的回落）
    # 条目 4：没有任务记录、last_result 正常（本地领先由 display_note 兜底改文案）


CFG = {"items": [
    {"id": "1", "name": "有任务的已恢复", "enabled": True, "have_upto": 9,
     "source_latest": 9, "last_result": "已是最新"},
    {"id": "2", "name": "两个源都挂", "enabled": True, "have_upto": 0,
     "source_latest": 12, "last_result": "频道搜索失败：[tgsearch] 失败：打开会话存储失败: open bolt: timeout"},
    {"id": "3", "name": "只有旧文案", "enabled": True, "have_upto": 0,
     "source_latest": 8, "last_result": "失败：源返回 403"},
    {"id": "4", "name": "人妻猎人51版", "enabled": True, "have_upto": 6,
     "source_latest": 3, "last_result": "已是最新"},
    {"id": "5", "name": "韵母攻略2048版第二季", "enabled": True, "have_upto": 0,
     "source_latest": 12, "last_result": "已是最新", "telegram_chat": "yumu_ch"},
    {"id": "6", "name": "停用的老条目", "enabled": False, "have_upto": 0,
     "source_latest": 0, "last_result": ""},
    {"id": "7", "name": "停用但也跑挂了", "enabled": False, "have_upto": 0,
     "source_latest": 0, "last_result": "失败：源站点 404"},
]}


def main() -> int:
    conn = db.open_db(DBP)
    seed_tasks(conn)

    # ---------- A 失败口径：按条目去重 ----------
    summary = st.failure_summary(conn, CFG)
    ids = [e["id"] for e in summary["items"]]
    check("A1 失败条目 = 2、3、7（按条目去重，条目 1 有 3 条失败但最近一条成功）",
          ids == ["2", "3", "7"], str(ids))
    check("A2 count 与明细一致", summary["count"] == len(ids), str(summary["count"]))
    check("A3 条目 2 的两条失败不重复计数", ids.count("2") == 1, str(ids))
    check("A4 原因按人话归类（open bolt 不再原样露出）",
          all("open bolt" not in k for k in summary["reasons"]),
          str(summary["reasons"]))
    check("A5 人话替换命中会话占用",
          "被下载器占用" in st.humanize_note(
              "频道搜索失败：[tgsearch] 失败：打开会话存储失败: open bolt: timeout"))
    check("A6 不认识的原文原样保留（不丢证据）",
          st.humanize_note("失败：源返回 403") == "失败：源返回 403")

    # ---------- B 逐集对齐 ----------
    have6 = st.item_state(CFG["items"][3])
    check("B1 本地 6 / 源 3 判为 ahead", have6 == "ahead", have6)
    check("B2 本地领先文案带两个数字",
          st.display_note(CFG["items"][3]) == "本地领先 3 集（源只到第 3 集）",
          st.display_note(CFG["items"][3]))
    check("B3 本地领先的条目不再显示「已是最新」",
          "已是最新" not in st.display_note(CFG["items"][3]))
    latest_item = {"have_upto": 12, "source_latest": 12, "enabled": True,
                   "last_result": "本地领先 3 集（源只到第 9 集）"}
    check("B4 源追上以后「本地领先」自动退回「已是最新」",
          st.display_note(latest_item) == "已是最新", st.display_note(latest_item))
    check("B5 普通条目原样显示上次结果",
          st.display_note({"have_upto": 0, "source_latest": 8,
                           "last_result": "失败：源返回 403"}) == "失败：源返回 403")
    check("B6 失败优先于停用（停用也要能看到它挂了）",
          st.item_state(CFG["items"][6]) == "failure", st.item_state(CFG["items"][6]))
    check("B7 源最新 = 本地判为最新",
          st.item_state({"have_upto": 9, "source_latest": 9, "enabled": True}) == "latest")
    check("B8 源比本地多判为待更新",
          st.item_state({"have_upto": 9, "source_latest": 12, "enabled": True}) == "behind")

    # ---------- C 清单检索与筛选 ----------
    check("C1 关键词命中剧名", len(st.filter_items(CFG["items"], "人妻")) == 1)
    check("C2 关键词命中频道（来源也能搜）",
          [i["id"] for i in st.filter_items(CFG["items"], "yumu_ch")] == ["5"])
    check("C3 大小写不敏感", len(st.filter_items(CFG["items"], "YUMU")) == 1)
    check("C4 失败筛选 = 2、3、7",
          [i["id"] for i in st.filter_items(CFG["items"], "", "失败待处理")] == ["2", "3", "7"])
    check("C5 本地领先筛选 = 4",
          [i["id"] for i in st.filter_items(CFG["items"], "", "本地领先")] == ["4"])
    check("C6 已停用筛选也包含跑挂了的停用条目",
          [i["id"] for i in st.filter_items(CFG["items"], "", "已停用")] == ["6", "7"])
    check("C7 关键词 + 状态叠加生效",
          [i["id"] for i in st.filter_items(CFG["items"], "韵母", "待更新")] == ["5"])
    check("C8 空关键词 + 全部 = 原清单", len(st.filter_items(CFG["items"], "", "全部")) == 7)

    # ---------- D 本轮统计的 ahead 桶 ----------
    board = core.ProgressBoard(total=2)
    board._flush = lambda *a, **k: None      # 别把临时算的东西写进真实 progress.json
    board.item_done({"name": "a", "status": "skip", "message": st.ahead_text(6, 3)})
    board.item_done({"name": "b", "status": "ok", "message": "已是最新"})
    stats = board.data["stats"]
    check("D1 本地领先单独记 ahead，不并进 ok",
          stats.get("ahead") == 1 and stats.get("ok") == 1, str(stats))
    check("D2 进度板默认就带 ahead 桶（旧调用方读不到也不会 KeyError）",
          "ahead" in core.ProgressBoard(total=1).data["stats"])

    # ---------- E 危险默认值 ----------
    defaults = core.default_config()["settings"]
    check("E1 默认重试次数 = 2", defaults.get("item_retries") == 2, str(defaults.get("item_retries")))
    check("E2 默认最小成片 = 5 MB",
          defaults.get("min_output_bytes") == 5 * 1024 * 1024,
          str(defaults.get("min_output_bytes")))
    old = {"item_retries": 0, "min_output_bytes": 1024}
    core._upgrade_settings(old)
    check("E3 旧默认值一次性抬升",
          old["item_retries"] == 2 and old["min_output_bytes"] == 5 * 1024 * 1024, str(old))
    check("E4 抬升记下 settings_rev（不会每次都再抬）",
          old.get("settings_rev") == 1, str(old))
    mine = {"item_retries": 0, "min_output_bytes": 1024, "settings_rev": 1}
    core._upgrade_settings(mine)
    check("E5 用户自己写回 0 / 1KB 之后不再被改",
          mine["item_retries"] == 0 and mine["min_output_bytes"] == 1024, str(mine))
    tuned = {"item_retries": 4}
    core._upgrade_settings(tuned)
    check("E6 用户设过的非默认值不动", tuned["item_retries"] == 4, str(tuned))
    # E7-E9：判坏片的运行时地板 = 1 MB（手改 json 写回 1024 也不许校验失效）
    tiny = TMP / "半截.mp4"
    tiny.write_bytes(b"x" * 2048)
    logs: list[str] = []
    r = core._verify_output_file(tiny, {"settings": {"min_output_bytes": 1024}},
                                 logs.append, require_duration=False)
    check("E7 手改 1024 也拦得住 2 KB 文件（运行时地板 1 MB）",
          not r.get("ok") and r.get("status") == "ZERO_BYTES", f"{r.get('status')}")
    big = TMP / "整片.mp4"
    big.write_bytes(b"x" * (3 * 1024 * 1024))
    r2 = core._verify_output_file(big, {"settings": {"min_output_bytes": 2097152}},
                                  logs.append, require_duration=False)
    check("E8 阈值 2 MB 时 3 MB 文件放行", bool(r2.get("ok")), f"{r2.get('status')}")
    r3 = core._verify_output_file(big, {"settings": {}}, logs.append, require_duration=False)
    check("E9 未设阈值时按默认 5 MB 判（3 MB 判坏）", not r3.get("ok"), f"{r3.get('status')}")

    # ---------- F 媒体库就地修复（重新定位） ----------
    libdb = db.open_db(TMP / "lib.db")
    oldp = TMP / "旧位置" / "剧-1.mp4"
    newp = TMP / "新位置" / "剧-1.mp4"
    newp.parent.mkdir(parents=True, exist_ok=True)
    newp.write_bytes(b"x" * 2048)
    with libdb:
        libdb.execute(
            "INSERT INTO file_record(id, asset_id, file_path, path_key, filename, "
            "extension, size_bytes, file_status, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("f-old", None, str(oldp), db.norm_key(oldp), oldp.name, "mp4", 2048,
             "MISSING", "2026-12-28T10:00:00", "2026-12-28T10:00:00"))
    res = lib_media.relocate_file(libdb, str(oldp), str(newp))
    row = libdb.execute("SELECT * FROM file_record WHERE id='f-old'").fetchone()
    check("F1 重新定位成功", bool(res.get("ok")), str(res))
    check("F2 索引指到新路径", str(row["file_path"]) == str(newp), str(row["file_path"]))
    check("F3 状态回到 OK（缺失行消失）", str(row["file_status"]) == "OK", str(row["file_status"]))
    check("F4 只改索引，文件原地没动", newp.exists())
    check("F5 新位置不存在时明确拒绝",
          lib_media.relocate_file(libdb, str(newp), str(TMP / "没有这个.mp4")).get("ok") is False)

    # 冲突：新路径已有记录 → 合并，不留两条抢同一个 path_key
    with libdb:
        libdb.execute(
            "INSERT INTO file_record(id, asset_id, file_path, path_key, filename, "
            "extension, size_bytes, file_status, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("f-extra", None, str(TMP / "没了.mp4"), db.norm_key(TMP / "没了.mp4"),
             "没了.mp4", "mp4", 0, "MISSING", "2026-12-28T10:00:00", "2026-12-28T10:00:00"))
    res2 = lib_media.relocate_file(libdb, str(TMP / "没了.mp4"), str(newp))
    n = libdb.execute("SELECT COUNT(*) c FROM file_record WHERE path_key=?",
                      (db.norm_key(newp),)).fetchone()["c"]
    check("F6 撞上已有记录时合并成一条", bool(res2.get("ok")) and n == 1, f"{res2} n={n}")
    libdb.close()

    conn.close()
    print()
    bad = [n for n, ok, _ in RESULTS if not ok]
    if bad:
        print(f"失败 {len(bad)} 项：" + "、".join(bad))
        return 1
    print(f"全部通过（{len(RESULTS)} 项）")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
