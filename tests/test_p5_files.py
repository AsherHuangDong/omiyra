"""P5：文件安全与校验的验证（T5.1–T5.6）。

跑法：
    python tests\\test_p5_files.py

覆盖：
V. 通用校验（存在/非零/可读/时长/哈希）
N. 命名模板（未知变量报错、缺失回退、防路径穿越、保留名）
U/M. 冲突唯一名与安全移动（同盘原子替换、跨盘复制→校验→删源）
B. 备份与恢复（SQLite Backup API、清单复制、保留份数、恢复前先自保）
S. schema v4 的受管清单 + 校验结果落库

全部在临时目录里做，不碰真机 library.db、watchlist.json 和用户的视频。
``ffmpeg`` 不可用时，与真实视频有关的用例会打印 SKIP 并计为通过（不当成失败，
但会写明跳过了什么）。
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import backup as bk            # noqa: E402
from engine import managed as managed_mod  # noqa: E402
from engine import naming as N             # noqa: E402
from engine import paths as P              # noqa: E402
from engine import verify as V             # noqa: E402
from storage import database as db         # noqa: E402
from storage import library as lib         # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_p5_"))
RESULTS: list[tuple[str, bool, str]] = []
FFMPEG = Path(r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe")
FFPROBE = Path(r"D:\ffmpeg-8.0.1-full_build\bin\ffprobe.exe")


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


def skip(name: str, why: str) -> None:
    RESULTS.append((name, True, "skip"))
    print(f"SKIP  {name}   —— {why}")


def make_video(path: Path, seconds: float = 1.0, size: str = "320x240") -> bool:
    if not FFMPEG.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration={seconds}",
         "-pix_fmt", "yuv420p", str(path)],
        capture_output=True, timeout=120,
    )
    return proc.returncode == 0 and path.exists() and path.stat().st_size > 1024


# ==========================================================================
# V. 校验
# ==========================================================================
def test_verify() -> None:
    print("\n== V. 通用文件校验 ==")
    work = TMP / "verify"
    work.mkdir(parents=True, exist_ok=True)

    res = V.verify_file(work / "不存在.mp4")
    check("V1 文件不存在 → MISSING 且不通过", res["status"] == V.MISSING and not res["ok"], res)

    empty = work / "空.mp4"
    empty.write_bytes(b"")
    res = V.verify_file(empty)
    check("V2 零字节 → ZERO_BYTES", res["status"] == V.ZERO_BYTES and not res["ok"], res)

    tiny = work / "太小.mp4"
    tiny.write_bytes(b"x" * 100)
    res = V.verify_file(tiny, min_bytes=1024)
    check("V3 小于下限 → ZERO_BYTES（不是只看是否为空）",
          res["status"] == V.ZERO_BYTES and not res["ok"], res)

    text = work / "文本.mp4"
    text.write_bytes(b"hello-video" * 400)
    res = V.verify_file(text)
    check("V4 可读但不查时长时通过", res["ok"] and res["readable"], res)
    check("V4 未要求时长时不做探测（duration 为空）", res["duration"] is None, res)

    res = V.verify_file(text, ffprobe=str(FFPROBE), require_duration=True)
    check("V5 要求时长但文件不是视频 → NO_DURATION 且不通过",
          res["status"] == V.NO_DURATION and not res["ok"], res)

    video = work / "真视频.mp4"
    if make_video(video, seconds=1.0):
        res = V.verify_file(video, ffprobe=str(FFPROBE), require_duration=True)
        check("V6 真视频 → 通过且能读到时长",
              res["ok"] and (res["duration"] or 0) > 0.3, res)
        check("V6 时长在 1 秒附近", abs(float(res["duration"]) - 1.0) < 0.6, res["duration"])

        res = V.verify_file(video, ffprobe=str(FFPROBE), require_duration=True,
                            expected_duration=30.0, duration_tolerance=1.0)
        check("V7 与期望时长差太多 → DURATION_MISMATCH",
              res["status"] == V.DURATION_MISMATCH and not res["ok"], res)

        res = V.verify_file(video, want_sha=True)
        again = V.verify_file(video, want_sha=True)
        check("V8 可选 SHA-256 算得出来且可复现",
              len(str(res["sha256"])) == 64 and res["sha256"] == again["sha256"], res["sha256"])
    else:
        skip("V6–V8 真视频校验", f"{FFMPEG} 不可用")

    head = V.readable(empty)
    check("V9 零字节文件判为不可读", head is False)
    check("V10 摘要带上中文状态", "通过" in V.summarise({"status": V.OK, "detail": "x.mp4"}))


# ==========================================================================
# N. 命名模板
# ==========================================================================
def test_naming() -> None:
    print("\n== N. 命名模板 ==")
    ctx = N.build_context("金鳞岂是池中物", source="柚子", filename="金鳞1-38", episodes="39-40")

    try:
        N.render("{titel}", ctx)
        check("N1 未知变量报错", False, "没有抛异常")
    except N.NamingError as exc:
        check("N1 未知变量报错且提示可用变量",
              "titel" in str(exc) and "{title}" in str(exc), str(exc))

    try:
        N.render("{title:>20}", ctx)
        check("N2 格式说明符被拒", False, "没有抛异常")
    except N.NamingError:
        check("N2 格式说明符被拒", True)

    try:
        N.render("{title", ctx)
        check("N3 括号不配对报错", False, "没有抛异常")
    except N.NamingError:
        check("N3 括号不配对报错", True)

    check("N4 空模板校验无问题", N.validate("") == [], N.validate(""))
    check("N4 路径分隔符被提示", any("路径" in x for x in N.validate("A/{title}")),
          N.validate("A/{title}"))

    stem, note = N.build_stem("{title}{episodes}", ctx, fallback="兜底")
    check("N5 模板生效且标记来源", stem == "金鳞岂是池中物39-40" and note == "template", (stem, note))

    ctx_missing = N.build_context("某剧", source="", filename="", episodes="")
    stem, note = N.build_stem("{source}", ctx_missing, fallback="某剧1-5")
    check("N6 变量没值时安全回退", stem == "某剧1-5" and note == "fallback", (stem, note))

    stem, _ = N.build_stem("../{title}", ctx, fallback="x")
    check("N7 防路径穿越：../ 被消掉且不带分隔符",
          ".." not in stem and "/" not in stem and "\\" not in stem, stem)

    stem, _ = N.build_stem("C:\\{title}", ctx, fallback="x")
    check("N8 绝对路径被收敛成文件名", ":" not in stem and "\\" not in stem, stem)

    stem, _ = N.build_stem("{title}", N.build_context("CON"), fallback="x")
    check("N9 Windows 保留名加前缀", stem.startswith("_CON"), stem)

    stem, _ = N.build_stem("{title}", N.build_context('a<b>c:d"e|f?g*h'), fallback="x")
    check("N10 非法字符被剔除", not any(c in stem for c in '<>:"|?*'), stem)

    stem, _ = N.build_stem("{title}", N.build_context("长" * 300), fallback="x")
    check("N11 超长名字被截断", len(stem) <= N.MAX_STEM, len(stem))

    import datetime as dt
    c2 = N.build_context("t", when=dt.date(2026, 12, 27))
    check("N12 date/year/month 按给定日期",
          (c2["date"], c2["year"], c2["month"]) == ("2026-12-27", "2026", "12"), c2)

    check("N13 提示串带示例", "示例" in N.describe("{title}"), N.describe("{title}"))


# ==========================================================================
# U/M. 冲突与移动
# ==========================================================================
def test_paths() -> None:
    print("\n== U/M. 唯一名与安全移动 ==")
    work = TMP / "paths"
    work.mkdir(parents=True, exist_ok=True)

    target = work / "剧名1-2.mp4"
    check("U1 不存在时原样返回", P.unique_path(target) == target)

    target.write_bytes(b"a")
    first = P.unique_path(target)
    check("U2 存在时给 _1", first == work / "剧名1-2_1.mp4", first)
    first.write_bytes(b"b")
    second = P.unique_path(target)
    check("U2 再冲突时给 _2", second == work / "剧名1-2_2.mp4", second)

    check("U3 同一文件判定为同一", P.same_file(target, work / "剧名1-2.mp4"))
    check("U3 不同文件判定为不同", not P.same_file(target, first))

    src = work / "源.bin"
    src.write_bytes(b"S" * 4096)
    dst = work / "子目录" / "目标.bin"
    mode = P.safe_replace(src, dst)
    check("M1 同盘替换返回 replace", mode == "replace", mode)
    check("M1 目标到位且源已消失", dst.exists() and not src.exists())
    check("M1 内容一致", dst.read_bytes() == b"S" * 4096)
    check("M3 目标目录不存在时自动创建", dst.parent.is_dir())

    try:
        P.safe_replace(work / "没这个.bin", work / "x.bin")
        check("M4 源不存在时报错", False, "没有抛异常")
    except FileNotFoundError:
        check("M4 源不存在时报错", True)

    # 跨盘：源放在 TMP（可能在 D:），目标放到项目盘（C:）
    project_drive = os.path.splitdrive(str(ROOT))[0].lower()
    tmp_drive = os.path.splitdrive(str(TMP))[0].lower()
    if project_drive and tmp_drive and project_drive != tmp_drive:
        cross_src = TMP / "跨盘源.bin"
        cross_src.write_bytes(b"C" * 4096)
        cross_dst = ROOT / ".work" / "p5_cross" / "跨盘目标.bin"
        mode = P.safe_replace(cross_src, cross_dst)
        check("M2 跨盘走 copy 模式", mode == "copy", mode)
        check("M2 跨盘后目标完整", cross_dst.exists() and cross_dst.stat().st_size == 4096)
        check("M2 跨盘成功后源已删", not cross_src.exists())
        check("M2 没有留下 .copying 残片", not (cross_dst.parent / "跨盘目标.bin.copying").exists())
        shutil.rmtree(cross_dst.parent, ignore_errors=True)
    else:
        skip("M2 跨盘复制", f"临时目录与项目同在 {project_drive or tmp_drive}，无处造跨盘")


# ==========================================================================
# S. schema v4 + 受管清单 + 校验落库
# ==========================================================================
def test_storage() -> None:
    print("\n== S. schema v4 与受管清单 ==")
    db_file = TMP / "storage" / "library.db"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    old_db_path = db.DB_PATH
    db.DB_PATH = db_file          # 让 managed_mod 的默认路径也落到临时库，别碰真机库
    conn = db.open_db(db_file)
    try:
        check("S1 建库到最新版本", db.schema_version(conn) == db.SCHEMA_VERSION,
              (db.schema_version(conn), db.SCHEMA_VERSION))
        check("S1 迁移条数跟迁移数一致", len(db.MIGRATIONS) == db.SCHEMA_VERSION,
              len(db.MIGRATIONS))
        counts = db.table_counts(conn)
        check("S2 managed_file 表已建且为空", counts.get("managed_file") == 0, counts)

        work = TMP / "storage" / "files"
        work.mkdir(parents=True, exist_ok=True)
        out = work / "剧名1-3.mp4"
        out.write_bytes(b"M" * 2048)
        db.mark_managed(conn, out, kind="output", item_id="item-1", origin="test")
        check("S3 登记后 is_managed 为真", db.is_managed(conn, out))
        check("S3 大小写/分隔符不同仍认得出同一文件",
              db.is_managed(conn, str(out).replace("\\", "/")))
        row = db.get_managed(conn, out)
        check("S3 记下了 kind/item_id/origin",
              row["kind"] == "output" and row["item_id"] == "item-1" and row["origin"] == "test", row)
        check("S4 按 kind 过滤只返回登记的",
              len(db.list_managed(conn, kind="output")) == 1
              and len(db.list_managed(conn, kind="material")) == 0)
        check("S4 计数按 kind 分组", db.count_managed(conn).get("output") == 1,
              db.count_managed(conn))
        check("S5 取消登记后不再是受管", db.unmark_managed(conn, out) == 1
              and not db.is_managed(conn, out))

        # 校验结果落库
        good = V.verify_file(out)
        lib.record_verify(conn, out, good)
        rec = conn.execute("SELECT * FROM file_record WHERE path_key=?",
                           (db.norm_key(out),)).fetchone()
        check("S6 校验通过写 file_status=OK", rec and rec["file_status"] == "OK", dict(rec) if rec else None)
        check("S6 last_verified_at 有值", bool(rec and rec["last_verified_at"]))

        bad_out = work / "坏的.mp4"
        bad_out.write_bytes(b"")
        bad = V.verify_file(bad_out)
        lib.record_verify(conn, bad_out, bad)
        rec2 = conn.execute("SELECT * FROM file_record WHERE path_key=?",
                            (db.norm_key(bad_out),)).fetchone()
        check("S6 校验失败写 file_status=BAD", rec2 and rec2["file_status"] == "BAD",
              dict(rec2) if rec2 else None)

        hashed = V.verify_file(out, want_sha=True)
        lib.record_verify(conn, out, hashed)
        rec3 = conn.execute("SELECT checksum_algorithm, checksum FROM file_record WHERE path_key=?",
                            (db.norm_key(out),)).fetchone()
        check("S7 哈希能写进 file_record",
              rec3 and rec3["checksum_algorithm"] == "sha256" and len(rec3["checksum"] or "") == 64,
              dict(rec3) if rec3 else None)

        db.init_db(conn)
        check("S8 迁移幂等（再跑一次版本不变）", db.schema_version(conn) == db.SCHEMA_VERSION)

        # 受管清单的对账与清理策略（T5.6）
        out2 = work / "在的成片.mp4"
        out2.write_bytes(b"x" * 2048)
        temp_file = work / "临时件.tmp"
        temp_file.write_bytes(b"t" * 512)
        gone = work / "已删的成片.mp4"
        db.mark_managed(conn, out2, kind=managed_mod.OUTPUT, item_id="item-2")
        db.mark_managed(conn, temp_file, kind=managed_mod.TEMP, item_id="item-2")
        db.mark_managed(conn, gone, kind=managed_mod.OUTPUT, item_id="item-3")

        info = managed_mod.audit()
        check("S9 对账数出总数与分类", info["total"] == 3 and info["by_kind"].get("output") == 2,
              info["by_kind"])
        check("S9 对账认出文件已不在的记录",
              [Path(r['file_path']).name for r in info["missing"]] == ["已删的成片.mp4"],
              info["missing"])

        plan = managed_mod.plan_cleanup(ttl_hours=0)
        check("S10 刚登记的临时件在 ttl=0 时算超时", len(plan["stale_temp"]) == 1,
              plan["stale_temp"])
        plan = managed_mod.plan_cleanup(ttl_hours=24)
        check("S10 ttl=24 时刚登记的不算超时", len(plan["stale_temp"]) == 0, plan["stale_temp"])
        check("S10 清理候选永远不含成片/素材",
              all(str(r.get("kind")) == managed_mod.TEMP for r in plan["stale_temp"]),
              plan["stale_temp"])

        check("S11 摘掉失效记录返回条数", managed_mod.forget_missing() == 1)
        check("S11 摘掉后清单不再有它", not db.is_managed(conn, gone))

        policy = managed_mod.describe_policy()
        check("S12 策略文案写明受管含义与不动成片",
              "只记录本程序自己写出" in policy and "不在清理范围" in policy, policy)
    finally:
        conn.close()
        db.DB_PATH = old_db_path


# ==========================================================================
# B. 备份与恢复
# ==========================================================================
def test_backup() -> None:
    print("\n== B. 备份与恢复 ==")
    tool = TMP / "tool"
    tool.mkdir(parents=True, exist_ok=True)
    db_file = tool / "library.db"
    conn = db.open_db(db_file)
    try:
        db.upsert_asset(conn, {"id": "a1", "title": "备份测试剧", "season": 1,
                               "media_type": "video", "kind": "local", "have_upto": 3,
                               "enabled": True, "status": "active"})
    finally:
        conn.close()
    (tool / "watchlist.json").write_text('{"items": []}', encoding="utf-8")
    (tool / "state.json").write_text('{"items": {}}', encoding="utf-8")

    info = bk.backup_database(db_file, tool)
    check("B1 生成备份文件", bool(info.get("path")) and Path(info["path"]).exists(), info)
    check("B1 备份文件非空", int(info.get("bytes") or 0) > 0, info)

    bk_conn = sqlite3.connect(info["path"])
    try:
        got = bk_conn.execute("SELECT COUNT(*) FROM asset").fetchone()[0]
        ver = bk_conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    finally:
        bk_conn.close()
    check("B1 备份里数据完整（1 条资产）", got == 1, got)
    check("B1 备份里 schema 版本保留", int(ver or 0) == db.SCHEMA_VERSION, ver)

    rows = bk.list_backups(tool)
    check("B2 备份列表能列出来", len(rows) == 1 and rows[0]["path"] == info["path"], rows)

    written = bk.backup_json(tool)
    check("B3 清单与状态都被复制", len(written) == 2, written)
    check("B3 复制出来的是合法 JSON",
          all(Path(p).read_text(encoding="utf-8").startswith("{") for p in written), written)

    # 造 3 份备份，只留 2 份
    for _ in range(3):
        bk.backup_database(db_file, tool, keep=2)
    keep_rows = bk.list_backups(tool)
    check("B4 按 keep 只保留最近 2 份", len(keep_rows) <= 2, len(keep_rows))

    # 恢复用"现在还在的那份"：prune 会把最早那份清掉，
    # 拿已被清掉的路径去恢复其实是"用户手快点了个已不存在的文件"，不该当成功路径测。
    alive = bk.list_backups(tool)
    check("B4 prune 后仍有可用备份", bool(alive), alive)
    target = alive[0]["path"]
    check("B4 选中的备份文件真实存在", Path(target).exists(), target)

    # 恢复：先改坏当前库，再从早先那份恢复
    conn = db.open_db(db_file)
    try:
        with conn:
            conn.execute("DELETE FROM asset")
        check("B5 恢复前当前库被改空",
              conn.execute("SELECT COUNT(*) FROM asset").fetchone()[0] == 0)
    finally:
        conn.close()

    out = bk.restore_database(target, db_file, tool)
    check("B5 恢复后 schema 版本正确", out["schema_version"] == db.SCHEMA_VERSION, out)
    check("B5 恢复前会自动留一份自保单", bool(out.get("safety_copy")) and
          Path(str(out["safety_copy"])).exists(), out)
    conn = db.open_db(db_file)
    try:
        check("B5 恢复后资产回来了",
              conn.execute("SELECT COUNT(*) FROM asset").fetchone()[0] == 1)
    finally:
        conn.close()

    policy = bk.describe_policy(tool)
    check("B6 说明里写明媒体文件不备份",
          "媒体文件" in policy and "不在这里备份" in policy, policy)


# ==========================================================================
# X. `_1` 唯一名后缀不能污染集数解析（P5 冲突改名 × 旧命名解析）
# ==========================================================================
def test_series_paths() -> None:
    print("\n== X. 唯一名后缀与集数解析 ==")
    import updater_core as uc

    core = uc.merge_core()
    names = ["测试剧1-3_1.mp4", "测试剧1-3.mp4", "剧名_2024.mp4", "剧名2-5_12.mp4"]
    got = [Path(p).name for p in uc._series_paths(core, names)]
    check("X1 冲突后缀被剥掉，正常名不动",
          got[1] == "测试剧1-3.mp4" and got[3] == "剧名2-5.mp4", got)
    check("X1 剥后缀后仍能定位到原剧", got[0] == "测试剧1-3.mp4", got[0])
    check("X2 解析不出集数的名字保持原样", got[2] == "剧名_2024.mp4", got[2])

    tmp = TMP / "series"
    tmp.mkdir(parents=True, exist_ok=True)
    a = tmp / "测试剧1-3_1.mp4"
    a.write_bytes(b"x")
    again = uc._series_paths(core, [str(a)])
    check("X3 传入绝对路径时保留原目录",
          Path(again[0]).parent == tmp and Path(again[0]).name == "测试剧1-3.mp4", again)


def main() -> int:
    print(f"临时目录：{TMP}")
    test_verify()
    test_naming()
    test_paths()
    test_series_paths()
    test_storage()
    test_backup()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n共 {len(RESULTS)} 项，失败 {len(failed)} 项")
    for name, _ok, detail in failed:
        print(f"  FAIL {name} -> {detail}")
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
