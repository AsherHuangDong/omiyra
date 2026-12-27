"""P2.1–P2.7 的验证：索引库、迁移自证、扫描幂等、缺失检测、元数据不阻断。

跑法：
    python tests\test_p2_migration.py

全部在 %TEMP% 下的临时目录里造数据，不碰真实 watchlist.json、library.db 和用户的视频。
文件名用「剧名1-N.mp4」是为了走真实的 updater_core.parse_merged_file（不 mock）。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from storage import database as db          # noqa: E402
from storage import library as lib          # noqa: E402
from storage import migrate_json as mig     # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_p2_"))
DBP_A = TMP / "db_a.db"
DBP_B = TMP / "db_b.db"
DBP_C = TMP / "db_c.db"
MEDIA = TMP / "media"
MEDIA.mkdir(parents=True, exist_ok=True)
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


def touch(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


# ==========================================================================
# A. 索引库
# ==========================================================================
def test_database() -> None:
    _DBP = DBP_A
    c = db.open_db(_DBP)
    check("A1 建库到最新版本", db.schema_version(c) == db.SCHEMA_VERSION,
          f"{db.schema_version(c)} vs {db.SCHEMA_VERSION}")
    counts = db.table_counts(c)
    # P3 起多了 source / discovered_item，表清单跟着 SCHEMA_VERSION 走
    check("A2 表都在且都是空的",
          all(counts.get(t) == 0 for t in
              ("asset", "file_record", "app_setting", "source", "discovered_item"))
          and counts.get("schema_migrations") == len(db.MIGRATIONS), str(counts))
    c.close()

    c2 = db.open_db(_DBP)
    check("A3 重复打开幂等（迁移不重复记录）",
          db.schema_version(c2) == db.SCHEMA_VERSION
          and db.table_counts(c2)["schema_migrations"] == len(db.MIGRATIONS))
    check("A4 路径键忽略大小写", db.norm_key(r"C:\A\b.mp4") == db.norm_key(r"c:\a\B.mp4"))

    db.upsert_asset(c2, {"id": "a1", "title": "同一部", "season": 1})
    db.upsert_asset(c2, {"id": "a1", "title": "同一部", "season": 1, "have_upto": 9})
    row = dict(c2.execute("SELECT have_upto FROM asset WHERE id='a1'").fetchone())
    check("A5 同 id 二次写入是更新而非新增", row["have_upto"] == 9 and db.table_counts(c2)["asset"] == 1, str(row))
    c2.close()


# ==========================================================================
# B. JSON → SQLite 迁移
# ==========================================================================
def build_cfg() -> dict:
    exists = touch(MEDIA / "甲剧1-2.mp4", 2048)
    return {
        "rev": 4,
        "settings": {"library_dir": str(MEDIA)},
        "items": [
            {"id": "i1", "name": "甲剧", "kind": "youzi", "enabled": True, "have_upto": 2,
             "season": 1, "merged_file": str(exists), "output_dir": str(MEDIA), "url": "https://example.invalid/x"},
            {"id": "i2", "name": "乙剧", "kind": "telegram", "enabled": False, "have_upto": 0,
             "season": 1, "merged_file": str(TMP / "已删除的片子1-4.mp4")},
            {"id": "i3", "name": "丙剧", "kind": "youzi", "enabled": True, "have_upto": 0, "season": 2},
        ],
    }


def test_migration() -> None:
    _DBP = DBP_B
    cfg = build_cfg()

    dry = mig.migrate(cfg, None, dry_run=True)  # type: ignore[arg-type]
    check("B1 dry-run 只算数", dry["assets"] == 3 and dry["files"] == 2, str(dry))

    wl = TMP / "watchlist.json"
    wl.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    bak = mig.backup_watchlist(wl, TMP / "backups")
    check("B2 备份字节一致", bak.exists() and bak.read_bytes() == wl.read_bytes(), str(bak))

    c = db.open_db(_DBP)
    rep = mig.migrate(cfg, c)
    check("B3 迁移自检通过", rep["verify_ok"] is True, str(rep.get("verify_detail")))
    check("B4 资产数 = 清单条数", rep["assets"] == 3 and db.table_counts(c)["asset"] == 3, str(rep))
    check("B5 成片入库 2 条，其中磁盘缺失 1 条",
          rep["files"] == 2 and rep["missing_files"] == 1, str(rep))
    miss = {r["path_key"] for r in lib.missing_files(c)}
    check("B6 缺失文件被标 MISSING 且记录仍在",
          db.norm_key(TMP / "已删除的片子1-4.mp4") in miss, str(len(miss)))

    # 人为破坏一条资产，自检必须发现
    with c:
        c.execute("DELETE FROM asset WHERE id='i3'")
    ok, detail = mig.verify(cfg, c)
    check("B7 自检能发现缺条", ok is False and detail["missing_in_db"] == ["i3"], str(detail))
    with c:
        c.execute("DELETE FROM file_record")
    c.close()


# ==========================================================================
# C. 扫描入库（幂等 / 缺失 / 复活）
# ==========================================================================
def test_scan() -> None:
    _DBP = DBP_C
    lib_dir = TMP / "lib"
    a3 = touch(lib_dir / "剧A1-3.mp4", 4096)
    a5 = touch(lib_dir / "剧A1-5.mp4", 8192)
    loose = touch(lib_dir / "子目录" / "一部散片.mp4", 1024)

    c = db.open_db(_DBP)
    r1 = lib.scan_and_ingest(c, lib_dir)
    check("C1 扫到 3 个文件", r1["files_on_disk"] == 3, str(r1))
    check("C2 同剧两个文件归到一个资产（剧A + 散片 = 2）",
          r1["assets_written"] == 2 and db.table_counts(c)["asset"] == 2, str(r1))
    row = c.execute("SELECT have_upto FROM asset WHERE title='剧A'").fetchone()
    check("C3 剧A 的已收录集数取最大（5）", int(row[0]) == 5, str(dict(row)))

    r2 = lib.scan_and_ingest(c, lib_dir)
    check("C4 二次扫描新增 0（幂等）", r2["files_new"] == 0 and r2["marked_missing"] == 0, str(r2))
    check("C5 文件记录数没有翻倍", db.table_counts(c)["file_record"] == 3, str(db.table_counts(c)))

    a5.unlink()
    r3 = lib.scan_and_ingest(c, lib_dir)
    check("C6 删掉一个文件后标 1 条缺失", r3["marked_missing"] == 1, str(r3))
    check("C7 资产数不减少（只标状态不删记录）",
          db.table_counts(c)["asset"] == 2 and db.table_counts(c)["file_record"] == 3, str(db.table_counts(c)))
    check("C8 缺失视图能看到它", any("剧A1-5" in r["filename"] for r in lib.missing_files(c)))

    touch(a5, 8192)
    r4 = lib.scan_and_ingest(c, lib_dir)
    check("C9 文件回来后被复活", r4["revived"] == 1 and not lib.missing_files(c), str(r4))

    # 重复检测：同名同大小放两份
    dup_src = lib_dir / "重复片1-1.mp4"
    touch(dup_src, 512)
    touch(lib_dir / "子目录" / "重复片1-1.mp4", 512)
    lib.scan_and_ingest(c, lib_dir)
    groups = lib.duplicate_groups(c)
    hit = [g for g in groups if g["filename"] == "重复片1-1.mp4"]
    check("C10 同名同大小被列为疑似重复", len(hit) == 1 and hit[0]["n"] == 2, str(hit[:1]))

    rows = lib.list_assets(c, query="剧A")
    check("C11 名称搜索命中", len(rows) == 1 and rows[0]["title"] == "剧A", str(rows[:1]))
    check("C12 缺失筛选可用", isinstance(lib.list_assets(c, status="missing"), list))
    c.close()


# ==========================================================================
# E. 元数据探测不阻断
# ==========================================================================
def test_probe() -> None:
    _DBP = DBP_C
    c = db.open_db(_DBP)
    res = lib.probe_metadata(c, ffprobe="", limit=3)
    ok = res.get("probed") == 0 and "failed" in res or res.get("skipped_reason")
    check("E1 假文件探测失败但不抛异常", bool(ok), str(res))
    c.close()


def main() -> int:
    test_database()
    test_migration()
    test_scan()
    test_probe()
    failed = [r for r in RESULTS if not r[1]]
    print()
    print(f"共 {len(RESULTS)} 项，失败 {len(failed)} 项")
    if failed:
        for name, _, detail in failed:
            print(f"  失败：{name}  {detail}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    code = main()
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
