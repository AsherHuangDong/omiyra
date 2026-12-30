# -*- coding: utf-8 -*-
"""真实库快照（v1.15.7 守门用）：库文件哈希 + 条目数，只读，不动库。

用法：py -3.12 .work/db_snapshot.py "库路径" ["库路径"...]
输出：一行 JSON（每个库一项）。哈希覆盖 `library.db`、`-wal`、`-shm` 三个文件，
      这样即使库正被别的进程以 WAL 模式打开（数据还在 -wal 里），前后也能比。
"""
import hashlib
import json
import os
import sqlite3
import sys


def _file_sha(path: str) -> str:
    if not os.path.exists(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(path: str) -> dict:
    p = os.path.abspath(path)
    info = {"path": p, "exists": os.path.exists(p),
            "sha256": _file_sha(p),
            "wal_sha256": _file_sha(p + "-wal"),
            "shm_sha256": _file_sha(p + "-shm")}
    if not info["exists"]:
        return info
    try:
        conn = sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True,
                               timeout=5.0)
        try:
            info["asset_total"] = int(conn.execute("select count(*) from asset").fetchone()[0])
            info["asset_active"] = int(conn.execute(
                "select count(*) from asset where status='active'").fetchone()[0])
            info["file_record_total"] = int(conn.execute(
                "select count(*) from file_record").fetchone()[0])
            info["title_juming"] = int(conn.execute(
                "select count(*) from asset where title like '剧名%'").fetchone()[0])
        finally:
            conn.close()
    except sqlite3.Error as exc:
        info["error"] = str(exc)
    return info


def main(argv=None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    print(json.dumps([snapshot(a) for a in args], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
