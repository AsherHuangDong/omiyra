# -*- coding: utf-8 -*-
"""v1.14.6：`relocate_file()` 改路径时必须连 `filename` / `extension` 一起改。

背景（2026-12-29 真机发现）：「有五个姐姐的我第一二季1-10.mp4」改名成「…第一季1-10.mp4」
并按季拆条后，`file_record.file_path` 已指到新名，但 `filename` 列还留着旧名——界面和
导出只要按 `filename` 取名字，就会把旧名露出来（名实不符又回来了）。
这组断言盯住「改路径三处一起走」和「历史漏改的能就地修正、且幂等」。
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


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="v1146_"))
    path = work / "library.db"
    conn = db.connect(path)
    db.init_db(conn)

    old = work / "某剧第一二季1-10.mp4"
    new = work / "某剧第一季1-10.mp4"
    new.write_bytes(b"x" * 32)
    db.upsert_file(conn, {
        "id": "f-1", "asset_id": None, "file_path": str(old), "size_bytes": 32,
        "file_status": "MISSING",
    })
    before = conn.execute(
        "SELECT filename, extension, file_status FROM file_record WHERE id='f-1'").fetchone()
    check(before["filename"] == old.name, f"预置文件名不对：{before['filename']}")

    rep = lib.relocate_file(conn, old, new)
    row = conn.execute("SELECT file_path, filename, extension, size_bytes, file_status "
                       "FROM file_record WHERE id='f-1'").fetchone()
    check(rep.get("ok") is True, f"relocate 失败：{rep}")
    check(row["file_path"] == str(new), f"file_path 没改：{row['file_path']}")
    check(row["filename"] == new.name, f"filename 还是旧名：{row['filename']}")
    check((row["extension"] or "") == ".mp4", f"extension 不对：{row['extension']}")
    check(row["size_bytes"] == 32 and row["file_status"] == "OK", f"大小/状态不对：{dict(row)}")

    # 历史漏改的行：filename 与 file_path 尾名不一致 → repair 修好，再跑一次不动
    conn.execute("UPDATE file_record SET filename='某剧第一二季1-10.mp4' WHERE id='f-1'")
    conn.commit()
    check(lib.repair_filenames(conn) == 1, "repair 应该修 1 行")
    check(lib.repair_filenames(conn) == 0, "repair 第二次应为 0（幂等）")
    row2 = conn.execute("SELECT filename FROM file_record WHERE id='f-1'").fetchone()
    check(row2["filename"] == new.name, f"repair 后仍是 {row2['filename']}")
    conn.close()

    for p in work.glob("*"):
        try:
            p.unlink()
        except OSError:
            pass
    try:
        work.rmdir()
    except OSError:
        pass

    print(f"通过 {ok} 项，失败 {len(bad)} 项")
    for b in bad:
        print("  ✗", b)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())

