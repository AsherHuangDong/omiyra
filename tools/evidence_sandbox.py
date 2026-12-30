# -*- coding: utf-8 -*-
"""取证/回归沙箱（v1.15.7）：把「数据目录」复制进临时目录，真实库一行都不碰。

做什么：
1. `<root>/library.db` —— 真实库的**一致性快照**（SQLite 在线备份，WAL 也安全）；
2. `<root>/watchlist.json` —— 真实清单的副本，但把 `library_dir` / `material_dir`
   改成沙箱内的空目录，条目的 `merged_file` 也平移到沙箱里，避免沙箱跑一轮
   追更把成片写进 F:\\girls；
3. 打印一行 JSON 给脚本读：沙箱路径、库哈希、条目数。

用法：
    py -3.12 tools\\evidence_sandbox.py --root "$env:TEMP\\omiyra-sbx" [--from-db 路径]
    py -3.12 tools\\evidence_sandbox.py --root ... --clean
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

DEFAULT_DB = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OMIYRA" / "library.db"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_db(src: Path, dst: Path) -> None:
    if dst.exists():
        for suffix in ("", "-wal", "-shm"):
            with suppress_oserror():
                Path(str(dst) + suffix).unlink()
    conn = sqlite3.connect("file:" + str(src).replace("\\", "/") + "?mode=ro", uri=True)
    try:
        out = sqlite3.connect(str(dst))
        try:
            conn.backup(out)
        finally:
            out.close()
    finally:
        conn.close()


class suppress_oserror:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return exc_type is not None and issubclass(exc_type, OSError)


def _remap_watchlist(src: Path, dst: Path, root: Path) -> dict:
    """清单副本：目录类字段全指向沙箱内的空目录，条目成片路径也平移过去。"""
    lib_dir = root / "成片库"
    mat_dir = root / "素材"
    lib_dir.mkdir(parents=True, exist_ok=True)
    mat_dir.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        return {"items": 0, "note": "no source watchlist"}
    data = json.loads(src.read_text(encoding="utf-8"))
    settings = data.setdefault("settings", {})
    settings["library_dir"] = str(lib_dir)
    settings["material_dir"] = str(mat_dir)
    moved = 0
    for item in data.get("items", []):
        merged = str(item.get("merged_file") or "")
        if not merged:
            continue
        item["merged_file"] = str(lib_dir / Path(merged).name)
        moved += 1
    dst.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"items": len(data.get("items", [])), "merged_remapped": moved,
            "library_dir": str(lib_dir), "material_dir": str(mat_dir)}


def build(root: Path, from_db: Path | None = None, clean: bool = False,
          watchlist: Path | None = None) -> dict:
    if clean and root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    for sub in ("logs", ".work", "成片库", "素材"):
        (root / sub).mkdir(exist_ok=True)
    info = {"sandbox": str(root), "test_mode_env": "OMIYRA_TEST_MODE=1",
            "sandbox_env": "OMIYRA_SANDBOX_ROOT=" + str(root),
            "root_env": "OMIYRA_ROOT=" + str(root)}
    src_db = Path(from_db) if from_db else DEFAULT_DB
    dst_db = root / "library.db"
    if src_db.exists():
        _copy_db(src_db, dst_db)
        conn = sqlite3.connect("file:" + str(dst_db).replace("\\", "/") + "?mode=ro",
                               uri=True)
        try:
            info["db_source"] = str(src_db)
            info["db_source_sha256"] = sha256_file(src_db)
            info["assets"] = int(conn.execute("select count(*) from asset").fetchone()[0])
        finally:
            conn.close()
        info["db"] = str(dst_db)
        info["db_sha256"] = sha256_file(dst_db)
    else:
        info["db"] = str(dst_db)
        info["db_source"] = ""
        info["note"] = "源库不存在，沙箱库将按 schema 新建"
    info["watchlist"] = _remap_watchlist(Path(watchlist) if watchlist
                                         else (REPO / "watchlist.json"),
                                         root / "watchlist.json", root)
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="取证沙箱：复制数据目录到临时目录")
    ap.add_argument("--root", required=True)
    ap.add_argument("--from-db", default="")
    ap.add_argument("--watchlist", default="")
    ap.add_argument("--clean", action="store_true")
    args = ap.parse_args(argv)
    info = build(Path(os.path.abspath(args.root)),
                 Path(args.from_db) if args.from_db else None, args.clean,
                 Path(args.watchlist) if args.watchlist else None)
    print(json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
