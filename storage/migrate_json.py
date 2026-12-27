# -*- coding: utf-8 -*-
"""把 watchlist.json 迁进 SQLite 索引库（P2.2）。

原则（与 docs/06 §7、§6.1 一致）：
- **不删原件**：`watchlist.json` 原样保留，DB 只是新增索引，出问题删 DB 重来即可；
- **迁移前先备份**：备份到 `.work/backups/watchlist-时间戳.json`，路径与字节数写进迁移报告；
- **迁完必须自证**：asset 条数与 id 集合逐一对齐，不一致就抛错、不宣布成功；
- 只在"资产"层面迁移，不搬剧名清单的业务语义（`--check` 的结论仍来自 JSON）。

用法：
    python -m storage.migrate_json --dry-run     # 只算数，不写库
    python -m storage.migrate_json              # 备份后写库并自检
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):      # 允许直接 python storage\migrate_json.py
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from storage import database as db  # noqa: E402


def backup_watchlist(src: Path, dest_dir: Optional[Path] = None) -> Path:
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(f"清单不存在：{src}")
    dest_dir = Path(dest_dir or (src.parent / ".work" / "backups"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"watchlist-{stamp}.json"
    shutil.copy2(src, dest)
    # 备份必须真的是同一份内容，否则不算备份
    if dest.read_bytes() != src.read_bytes():
        raise IOError(f"备份校验失败：{dest}")
    return dest


def asset_row_from_item(item: dict) -> dict:
    """把一条追更清单条目映射成 asset 行。meta 里保留来源与成片位置。"""
    meta = {
        k: item.get(k)
        for k in ("sources", "url", "chat", "chat_title", "merged_file", "output_dir", "note", "season")
        if item.get(k) not in (None, "", [])
    }
    return {
        "id": str(item["id"]),
        "title": str(item.get("name") or "").strip() or "未命名",
        "season": int(item.get("season") or 1),
        "media_type": "video",
        "kind": item.get("kind") or "youzi",
        "have_upto": int(item.get("have_upto") or 0),
        "enabled": bool(item.get("enabled", True)),
        "status": "active" if item.get("enabled", True) else "disabled",
        "meta_json": json.dumps(meta, ensure_ascii=False),
    }


def file_row_for_item(item: dict, asset_id: str) -> Optional[dict]:
    raw = str(item.get("merged_file") or "").strip()
    if not raw:
        return None
    path = Path(raw)
    try:
        size = path.stat().st_size
        status = "OK"
    except OSError:
        size = 0
        status = "MISSING"
    return {
        "id": f"f-{asset_id}",
        "asset_id": asset_id,
        "file_path": raw,
        "path_key": db.norm_key(raw),
        "filename": path.name,
        "extension": path.suffix.lower(),
        "size_bytes": size,
        "file_status": status,
    }


def migrate(cfg: dict, conn, dry_run: bool = False) -> dict:
    """把 cfg["items"] 写进库。返回报告 dict（含自检结果）。"""
    items = list(cfg.get("items") or [])
    report = {"items": len(items), "assets": 0, "files": 0, "missing_files": 0, "dry_run": dry_run}

    if dry_run:
        report["assets"] = len(items)
        report["files"] = sum(1 for i in items if str(i.get("merged_file") or "").strip())
        return report

    for item in items:
        if not item.get("id"):
            continue
        row = asset_row_from_item(item)
        db.upsert_asset(conn, row)
        report["assets"] += 1
        frow = file_row_for_item(item, row["id"])
        if frow:
            db.upsert_file(conn, frow)
            report["files"] += 1
            if frow["file_status"] == "MISSING":
                report["missing_files"] += 1

    db.set_setting(conn, "migrated_from", json.dumps({
        "source": "watchlist.json",
        "at": db.now_text(),
        "items": len(items),
    }, ensure_ascii=False))

    ok, detail = verify(cfg, conn)
    report["verify_ok"] = ok
    report["verify_detail"] = detail
    return report


def verify(cfg: dict, conn) -> tuple[bool, dict]:
    """迁移自检：条数与 id 集合都必须对上。"""
    want_ids = {str(i["id"]) for i in (cfg.get("items") or []) if i.get("id")}
    got_ids = {r[0] for r in conn.execute("SELECT id FROM asset")}
    fam_ids = {r[0] for r in conn.execute("SELECT asset_id FROM file_record WHERE asset_id IS NOT NULL")}
    detail = {
        "want_items": len(want_ids),
        "db_assets": len(got_ids),
        "missing_in_db": sorted(want_ids - got_ids)[:5],
        "extra_in_db": sorted(got_ids - want_ids)[:5],
        "file_assets": len(fam_ids),
        "file_assets_not_in_items": sorted(fam_ids - want_ids)[:5],
    }
    ok = (len(want_ids) == len(got_ids)) and not detail["missing_in_db"] and not detail["extra_in_db"] \
        and not detail["file_assets_not_in_items"]
    return ok, detail


def rebuild_index(conn, log=print) -> dict:
    """从磁盘重建成片索引（P2.3/P2.4 的入口，先按"以磁盘为准"处理）。

    只动 file_record：库里存在但磁盘消失的 → MISSING；磁盘新出现的 → 新增/复活。
    不删任何 asset，也不删任何 file_record 行。
    """
    from storage import library as lib  # 延迟导入，避免循环

    return lib.scan_and_ingest(conn, log=log)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="watchlist.json → SQLite 索引库")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库、不备份")
    parser.add_argument("--db", default="", help="索引库路径（默认程序目录 library.db）")
    parser.add_argument("--watchlist", default="", help="清单路径（默认程序目录 watchlist.json）")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parent.parent
    wl = Path(args.watchlist) if args.watchlist else root / "watchlist.json"
    dbp = Path(args.db) if args.db else root / db.DB_NAME

    if not wl.exists():
        print(f"清单不存在：{wl}")
        return 2
    cfg = json.loads(wl.read_text(encoding="utf-8"))

    if args.dry_run:
        rep = migrate(cfg, None, dry_run=True)  # type: ignore[arg-type]
        print(f"[dry-run] 清单 {rep['items']} 条，其中带成片的 {rep['files']} 条；未写库。")
        return 0

    bak = backup_watchlist(wl)
    print(f"已备份清单：{bak}（{bak.stat().st_size} 字节）")

    conn = db.open_db(dbp)
    try:
        rep = migrate(cfg, conn)
    finally:
        conn.close()

    print(f"写入资产 {rep['assets']} 条、文件 {rep['files']} 条（其中磁盘上暂缺 {rep['missing_files']} 条）")
    if rep["verify_ok"]:
        print(f"自检通过：{rep['verify_detail']}")
        return 0
    print(f"自检失败，索引库不可信：{rep['verify_detail']}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
