# -*- coding: utf-8 -*-
"""集级账本（v1.10）自测：账本读写、缺集定位、日志回溯、体检接入。

这个测试的意义：账本是"缺哪一集"的唯一依据，一条记错就会让体检误报或漏报。
所以每级证据（合并记账 / 日志回溯 / 按集数估算）各造一遍，缺集的两种情形
（中间缺号 = 硬性、末段缺 = 日志不全 = info）也要分别验到。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    os.environ["OMIYRA_DB"] = str(base / "library.db")

    from storage import database as db_lib
    from engine import episodes as ep

    # --- 1. 迁移：降到 7 并建出 episode 表，且可重复跑 -------------------------
    conn = db_lib.connect(base / "library.db")
    db_lib.init_db(conn)
    v1 = db_lib.schema_version(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(episode)").fetchall()}
    idx = {r[1] for r in conn.execute("PRAGMA index_list(episode)").fetchall()}
    db_lib.init_db(conn)                      # 再跑一次：迁移必须幂等
    v2 = db_lib.schema_version(conn)
    check("schema 升到 7", v1 == 7 and v2 == 7, f"{v1} -> {v2}")
    check("episode 表字段齐", {"asset_id", "episode_no", "start_sec", "end_sec",
                              "duration", "source", "verified", "note"} <= cols,
          str(sorted(cols)))
    check("唯一索引 uq_episode_asset_no 建了", "uq_episode_asset_no" in idx, str(sorted(idx)))
    conn.close()

    # --- 2. write / load 往返：整体替换、按集号排序 ----------------------------
    rows = [
        {"episode_no": 2, "start_sec": 100.0, "end_sec": 200.0, "duration": 100.0,
         "source": "log", "verified": 0},
        {"episode_no": 1, "start_sec": 0.0, "end_sec": 100.0, "duration": 100.0,
         "source": "merge", "verified": 1, "note": "旧成片"},
    ]
    n = ep.write("a1", rows)
    got = ep.load("a1")
    check("write 落两条", n == 2 and len(got) == 2, f"{n} / {len(got)}")
    check("load 按集号升序", [r["episode_no"] for r in got] == [1, 2],
          str([r["episode_no"] for r in got]))
    check("字段原样保存", got[0]["source"] == "merge" and int(got[0]["verified"]) == 1
          and abs(float(got[0]["duration"]) - 100.0) < 1e-6, str(got[0]))
    ep.write("a1",
             [{"episode_no": 1, "start_sec": 0.0, "end_sec": 90.0, "duration": 90.0,
               "source": "merge", "verified": 1}])
    check("write 是整体替换，不是追加", len(ep.load("a1")) == 1, str(len(ep.load("a1"))))

    # --- 3. rows_from_segments：起止累加，保留传入的来源与校验 ----------------
    segs = [{"episode_no": 1, "duration": 600.0, "source": "log", "verified": 0},
            {"episode_no": 2, "duration": 600.0, "source": "log", "verified": 0},
            {"episode_no": 3, "duration": 636.0, "source": "merge", "verified": 1}]
    built = ep.rows_from_segments(Path("F:/girls/y1-3.mp4"), segs)
    check("rows_from_segments 条数", len(built) == 3, str(len(built)))
    check("起点累加正确", abs(float(built[2]["start_sec"]) - 1200.0) < 1e-6, str(built[2]))
    check("终点等于起点+本集", abs(float(built[2]["end_sec"]) - 1836.0) < 1e-6, str(built[2]))
    check("逐段传入的 source/verified 优先", built[2]["source"] == "merge"
          and int(built[2]["verified"]) == 1, str(built[2]))
    check("file_path 带进账本", built[0]["file_path"] == "F:\\girls\\y1-3.mp4"
          or built[0]["file_path"] == str(Path("F:/girls/y1-3.mp4")), str(built[0]["file_path"]))

    # --- 4. missing / summary ------------------------------------------------
    mid = [{"episode_no": n, "duration": 600.0, "source": "merge", "verified": 1}
           for n in (1, 2, 4, 5)]
    check("缺号能挑出中间那一集", ep.missing(mid, 5) == [3], str(ep.missing(mid, 5)))
    tail = [{"episode_no": n, "duration": 600.0, "source": "log", "verified": 0}
            for n in (1, 2, 3)]
    check("末段缺号也算缺", ep.missing(tail, 4) == [4], str(ep.missing(tail, 4)))
    check("水位低于账本末集不算缺", ep.missing(tail, 2) == [], str(ep.missing(tail, 2)))
    s = ep.summary(tail)
    check("summary 汇总", s["count"] == 3 and s["first"] == 1 and s["last"] == 3
          and abs(s["duration"] - 1800.0) < 1e-6 and s["verified"] == 0, str(s))

    # --- 5. estimate_from_duration：按时长均分，标成估算 ----------------------
    n = ep.estimate_from_duration("a2", Path("F:/girls/z1-6.mp4"), 3600.0, 6)
    est = ep.load("a2")
    check("估算生成 6 集", n == 6 and len(est) == 6, f"{n} / {len(est)}")
    check("估算是均分且未校验", abs(float(est[0]["duration"]) - 600.0) < 1e-6
          and est[0]["source"] == "estimate" and int(est[0]["verified"]) == 0, str(est[0]))

    # --- 6. 日志回溯：第二轮沿用账本、只追加新段 ------------------------------
    logdir = base / "logs"
    logdir.mkdir()
    # 首轮：旧成片 1-2（把 1-2.mp4 当第一段），再并第 3 集
    (logdir / "2026-01-01.log").write_text("\n".join([
        "[10:00:00] 【1/132】测试剧（youzi）",
        "[10:00:02] [00:00:00] 测试剧1-2：1920x1080 · 25fps · 00:20:00 · 10.0MB",
        "[10:00:02] [00:20:00] 测试剧3：1920x1080 · 25fps · 00:10:40 · 5.0MB",
        "[10:00:03] 开始合并 2 个片段",
        "[10:01:00] ✓ 完成：F:\\girls\\测试剧\\测试剧1-3.mp4（合计 00:30:40）",
    ]), encoding="utf-8")
    # 第二轮：旧成片变 1-3，再并第 4 集
    (logdir / "2026-01-02.log").write_text("\n".join([
        "[10:00:00] 【1/132】测试剧（youzi）",
        "[10:00:02] [00:00:00] 测试剧1-3：1920x1080 · 25fps · 00:30:40 · 15.0MB",
        "[10:00:02] [00:30:40] 测试剧4：1920x1080 · 25fps · 00:10:20 · 5.0MB",
        "[10:00:03] 开始合并 2 个片段",
        "[10:01:00] ✓ 完成：F:\\girls\\测试剧\\测试剧1-4.mp4（合计 00:41:00）",
    ]), encoding="utf-8")
    res = ep.rebuild_from_logs(logdir, {"测试剧": "a3", "另一部": "zzz"})
    led = ep.load("a3")
    check("日志回溯只认清单里的剧名", res["items"] == 1, str(res))
    check("第二轮把 1-4 全建出来", [r["episode_no"] for r in led] == [1, 2, 3, 4],
          str([r["episode_no"] for r in led]))
    check("首轮无账本 → 旧成片按集数均分", led[0]["source"] == "log"
          and abs(float(led[0]["duration"]) - 600.0) < 1e-6, str(led[0]))
    check("新段用精确时长并标 verified", abs(float(led[3]["duration"]) - 620.0) < 1e-6
          and int(led[3]["verified"]) == 1, str(led[3]))
    check("第二轮的旧成片沿用上一轮账本（不被均分覆盖）",
          abs(float(led[2]["duration"]) - 640.0) < 1e-6, str(led[2]))
    check("账本累计与旧成片时长对得上 → drift 空", not res["drift"], str(res["drift"]))

    # --- 7. 体检接入：中间缺号 = 硬性；末段缺 = info --------------------------
    from engine import audit as audit_mod
    lib = base / "库"
    lib.mkdir()
    (lib / "缺中间1-5.mp4").write_bytes(b"x")
    (lib / "只到第三1-4.mp4").write_bytes(b"x")
    cfg = {"items": [
        {"id": "m1", "name": "缺中间", "merged_file": str(lib / "缺中间1-5.mp4"),
         "have_upto": 5, "enabled": True},
        {"id": "m2", "name": "只到第三", "merged_file": str(lib / "只到第三1-4.mp4"),
         "have_upto": 4, "enabled": True},
    ]}
    ep.write("m1",
             [{"episode_no": k, "start_sec": 0, "end_sec": 1, "duration": 600.0,
               "source": "merge", "verified": 1, "file_path": str(lib / "缺中间1-5.mp4")}
              for k in (1, 2, 4, 5)])
    ep.write("m2",
             [{"episode_no": k, "start_sec": 0, "end_sec": 1, "duration": 600.0,
               "source": "log", "verified": 0, "file_path": str(lib / "只到第三1-4.mp4")}
              for k in (1, 2, 3)])
    ares = audit_mod.audit(cfg, probe=False, label="测试库")
    kinds = [(p["name"], p["level"], p["detail"]) for p in ares["problems"]
             if p["kind"] == "集表缺集"]
    hard = [k for k in kinds if k[1] != "info"]
    soft = [k for k in kinds if k[1] == "info"]
    check("中间缺号记成硬性", len(hard) == 1 and hard[0][0] == "缺中间", str(kinds))
    check("末段缺号只记 info", len(soft) == 1 and soft[0][0] == "只到第三", str(kinds))
    st = audit_mod.summary_text(ares)
    expect_hard = sum(1 for p in ares["problems"] if p.get("level") != "info")
    check("结论行的硬性数与 problems 一致（info 不混进去）",
          f"硬性问题 {expect_hard} 处" in st, st)
    check("结论行单独写出提示条数", "提示 1 处" in st, st)
    check("账本统计进了结果", ares["ledger"]["built"] == 2, str(ares.get("ledger")))

print()
if fails:
    print(f"{len(fails)} 项失败：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
