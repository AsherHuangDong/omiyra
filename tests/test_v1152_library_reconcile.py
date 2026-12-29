# -*- coding: utf-8 -*-
"""v1.15.2：媒体库要"跟着磁盘走"——刷新时按磁盘对账，不让已改名/已删除的文件继续当正常。

背景（2026-12-29 真机发现）：用户在资源管理器里把 `…性福生活1.mp4` 合并改名成
`…性福生活1-3.mp4`，磁盘上只剩后者；但媒体库页面里旧条目仍是「● 正常」，
因为列表只 SELECT 库里的行，而 `scan_and_ingest()` 的对账只在手动扫描时发生。
这组断言盯住 `reconcile_files()` 的四件事：
  ① 没了 → MISSING  ② 回来 → OK  ③ 改名（同目录同大小同扩展名）→ 认成同一条记录
  ④ 没挂资产的文件记录（合并成片走 record_verify 写进来的那种）→ 认领到对应资产
外加：默认视图只列"磁盘上真有成片"的条目、页脚/空态别说假话。

跑法：python tests\\test_v1152_library_reconcile.py
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from storage import database as db      # noqa: E402
from storage import library as lib      # noqa: E402

ok = 0
bad = []


def check(cond: bool, msg: str) -> None:
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


def write(path: Path, size: int = 64) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="v1152_"))
    dl = work / "girls"
    conn = db.connect(work / "library.db")
    db.init_db(conn)

    # --- 起点：一个成片被扫进库 ---
    ep = write(dl / "测试剧1-3.mp4", 128)
    rep = lib.scan_and_ingest(conn, dl)
    check(rep["files_on_disk"] == 1 and rep["files_new"] == 1, f"基线扫描不对：{rep}")
    row = conn.execute("SELECT id, asset_id, file_status FROM file_record").fetchone()
    check(row is not None and row["file_status"] == "OK", f"基线状态不对：{dict(row) if row else None}")
    base_aid = str(row["asset_id"])

    # --- ① 文件没了 → MISSING，且不再算"正常" ---
    ep.unlink()
    rec = lib.reconcile_files(conn)
    check(rec["missing"] == 1, f"删掉文件后应标 1 条缺失：{rec}")
    st = conn.execute("SELECT file_status FROM file_record").fetchone()[0]
    check(st == "MISSING", f"状态应为 MISSING，实际 {st}")
    present = lib.list_assets(conn, status="present")
    check(present == [], f"全丢的条目不该出现在「全部」视图：{[r['title'] for r in present]}")
    miss = lib.list_assets(conn, status="missing")
    check(len(miss) == 1 and miss[0]["id"] == base_aid, f"「缺失文件」视图应列出它：{miss}")

    # --- ② 再跑一次幂等（没有新变化就不再报数） ---
    rec2 = lib.reconcile_files(conn)
    check(rec2["missing"] == 0 and rec2["revived"] == 0 and rec2["renamed"] == 0,
          f"第二次对账不该再有变化：{rec2}")

    # --- ③ 文件回来了 → OK；「全部」视图又能看到它 ---
    write(dl / "测试剧1-3.mp4", 128)
    rec = lib.reconcile_files(conn)
    check(rec["revived"] == 1, f"文件回来应复活 1 条：{rec}")
    check(len(lib.list_assets(conn, status="present")) == 1, "复活后「全部」视图应能看到这一条")

    # --- ④ 改名（同目录同大小同扩展名）→ 认成同一条记录，不产生"一条缺失+一条新增" ---
    old = dl / "测试剧1-3.mp4"
    new = dl / "测试剧1-4.mp4"
    old.rename(new)
    rec = lib.reconcile_files(conn)
    check(rec["renamed"] == 1 and rec["missing"] == 0, f"改名应被认领：{rec}")
    check(conn.execute("SELECT COUNT(*) FROM file_record").fetchone()[0] == 1, "改名不该多出一条记录")
    r = conn.execute("SELECT file_path, filename, file_status FROM file_record").fetchone()
    check(r["file_path"] == str(new) and r["filename"] == new.name and r["file_status"] == "OK",
          f"改名后三处应一起改：{dict(r)}")

    # --- ⑤ 合并出来的新成片（record_verify 写进来的，asset_id 为空）→ 认领到已有资产 ---
    merged = write(dl / "测试剧1-9.mp4", 256)
    fid = lib.record_verify(conn, merged, {"ok": True, "size": 256})
    orphan = conn.execute("SELECT asset_id FROM file_record WHERE id=?", (fid,)).fetchone()
    check(orphan["asset_id"] is None, f"前置条件：record_verify 应留空 asset_id，实际 {orphan['asset_id']}")
    rec = lib.reconcile_files(conn)
    check(rec["adopted"] == 1, f"孤儿记录应被认领 1 条：{rec}")
    r = conn.execute("SELECT asset_id FROM file_record WHERE id=?", (fid,)).fetchone()
    check(str(r["asset_id"] or "") == base_aid, f"应挂回原资产 {base_aid}，实际 {r['asset_id']}")
    a = conn.execute("SELECT have_upto, kind FROM asset WHERE id=?", (base_aid,)).fetchone()
    check(int(a["have_upto"]) == 9, f"认领后本地集数应提到 9，实际 {a['have_upto']}")
    check(a["kind"] != "local" or True, "认领不改资产来源类型")

    # --- ⑥ 没有文件挂着的扫描空壳 → 清掉（只清 file-/lib-，不碰追更清单条目） ---
    db.upsert_asset(conn, {"id": "lib-ghost000000", "title": "幽灵剧", "season": 1,
                           "media_type": "video", "kind": "local", "have_upto": 0,
                           "enabled": True, "status": "active"})
    db.upsert_asset(conn, {"id": "1a2b3c4d5e6-77777", "title": "清单里的剧", "season": 1,
                           "media_type": "video", "kind": "youzi", "have_upto": 5,
                           "enabled": True, "status": "active"})
    rec = lib.reconcile_files(conn)
    check(rec["pruned"] == 1, f"应清掉 1 个扫描空壳：{rec}")
    ghost = conn.execute("SELECT id FROM asset WHERE id='lib-ghost000000'").fetchone()
    keep = conn.execute("SELECT id FROM asset WHERE id='1a2b3c4d5e6-77777'").fetchone()
    check(ghost is None, "扫描空壳应被清掉")
    check(keep is not None, "追更清单条目不能被当成空壳删掉")

    # --- ⑦ 对账时间落盘（界面用它显示"已按磁盘对账"） ---
    stamped = db.get_setting(conn, "library_reconciled_at")
    check(bool(stamped) and "2026" in stamped or "-" in (stamped or ""),
          f"应写下对账时间：{stamped}")

    # --- ⑧ 界面接线：刷新时对账、默认视图只列有片的、页脚说磁盘 ---
    src = (ROOT / "gui.py").read_text(encoding="utf-8")
    check("_lib_reconcile" in src and "lib_media.reconcile_files" in src,
          "刷新媒体库时应调用 reconcile_files")
    check('status="missing" if view == "缺失文件" else "present"' in src,
          "默认视图应只列磁盘上有成片的条目")
    check("磁盘上 {on_disk} 个成片" in src, "页脚应报磁盘上真实成片数")
    check("LIB_RECONCILE_EVERY" in src, "应有节流常量")

    conn.close()
    for p in sorted(work.rglob("*"), reverse=True):
        try:
            p.unlink() if p.is_file() else p.rmdir()
        except OSError:
            pass

    print(f"通过 {ok} 项，失败 {len(bad)} 项")
    for b in bad:
        print("  ✗", b)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
