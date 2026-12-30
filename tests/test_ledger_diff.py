# -*- coding: utf-8 -*-
"""账本 ↔ 磁盘双向差集与 checksum 补算的自测：造一份"什么都缺"的小库。

为什么要有这个测试：真实库跑出「账本独有 24、磁盘独有 3」时，必须能证明脚本真的
在比对，而不是空跑；补哈希也必须能证明「只补空值、算过的绝不重算、大小变了就不写」。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import ledger_diff as ld  # noqa: E402

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


def make_db(root: Path, rows: list[dict], records: list[dict]) -> None:
    con = sqlite3.connect(root / "library.db")
    con.executescript(
        """
        create table episode (id integer primary key, asset_id text, file_path text,
                              episode_no integer, start_sec real, end_sec real, duration real,
                              source text default 'merge', verified integer default 0,
                              note text, created_at text, updated_at text);
        create table file_record (id text primary key, asset_id text, file_path text,
                                  path_key text, filename text, extension text, size_bytes integer,
                                  checksum_algorithm text, checksum text, duration real,
                                  width integer, height integer, file_status text,
                                  last_verified_at text, created_at text, updated_at text);
        create table asset (id text primary key, title text, season integer default 1);
        """
    )
    for e in rows:
        con.execute(
            "insert into episode (asset_id, file_path, episode_no, source, verified, note) "
            "values (?,?,?,?,?,?)",
            (e.get("asset", "a1"), e["path"], e.get("no", 1), e.get("source", "merge"),
             1 if e.get("verified") else 0, e.get("note", "")),
        )
    for r in records:
        con.execute(
            "insert into file_record (id, file_path, path_key, filename, size_bytes, checksum) "
            "values (?,?,?,?,?,?)",
            (r["id"], r["path"], r["path"].lower(), Path(r["path"]).name, r.get("size"), r.get("checksum")),
        )
    con.commit()
    con.close()


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    lib = base / "成片"
    lib.mkdir()
    a = lib / "甲剧1-2.mp4"
    b = lib / "乙剧1-1.mp4"
    est = lib / "丙剧1-3.mp4"
    d = lib / "丁剧1-1.mp4"          # 盘上有、任何表里都没有
    for f in (a, b, est, d):
        f.write_bytes(b"x" * 1024)
    (lib / "半成品1-1.mp4.part").write_bytes(b"x")
    (lib / "说明.txt").write_text("x", encoding="utf-8")

    # 账本：a 有文件依据；lost 只在账本；est 只有推算记录；old 指向一个大小对不上的
    rows = [
        {"path": str(a), "no": 1, "verified": True},
        {"path": str(a), "no": 2, "verified": True},
        {"path": str(lib / "丢了的1-4.mp4"), "no": 1, "verified": True},
        {"path": str(est), "no": 1, "verified": False, "note": "旧成片按集数均分"},
        {"path": str(est), "no": 2, "verified": False, "note": "旧成片按集数均分"},
    ]
    records = [
        {"id": "f1", "path": str(a), "size": 1024},
        {"id": "f2", "path": str(lib / "丢了的1-4.mp4"), "size": 999},
        {"id": "f3", "path": str(est), "size": 999999},              # 空哈希 + 大小对不上
        {"id": "f4", "path": str(b), "size": 1024, "checksum": "deadbeef"},  # 已有哈希，绝不重算
    ]
    make_db(base, rows, records)
    cfg = {"items": [{"name": "甲剧", "output_dir": str(lib), "merged_file": str(a)},
                     {"name": "乙剧", "output_dir": str(lib), "merged_file": str(b)}]}
    (base / "watchlist.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    res = ld.build_diff(base, cfg)
    v = res["verified_vs_disk"]
    r = res["record_vs_disk"]

    print("[1] 只扫成片目录、跳过半成品与非视频")
    check("磁盘侧只认 4 个视频", res["disk"]["count"] == 4, str(res["disk"]["count"]))
    check(".part 半成品不算", not any(".part" in p for p in res["disk_map"]))

    print("[2] verified 集合与磁盘的双向差集")
    check("两边都有 1 个", len(v["matched"]) == 1, str(v["matched"]))
    check("账本独有 = 丢了的1-4", len(v["only_ledger"]) == 1
          and v["only_ledger"][0].endswith("丢了的1-4.mp4"), str(v["only_ledger"]))
    check("磁盘独有 = 乙剧 + 丙剧 + 丁剧", len(v["only_disk"]) == 3, str(v["only_disk"]))

    print("[3] estimate 记录不参与文件差集，但要单独列出")
    check("丙剧被列为“仅有推算”", any(p.endswith("丙剧1-3.mp4") for p in res["estimate_only_paths"]))
    check("甲剧不算推算", not any(p.endswith("甲剧1-2.mp4") for p in res["estimate_only_paths"]))
    check("账本行数口径", res["stats"]["episode_rows"] == 5 and res["stats"]["episode_verified"] == 3,
          str(res["stats"]))

    print("[4] file_record 差集")
    check("索引独有 1（丢了的）", len(r["only_ledger"]) == 1, str(r["only_ledger"]))
    check("磁盘独有 1（丁剧）", len(r["only_disk"]) == 1
          and r["only_disk"][0].endswith("丁剧1-1.mp4"), str(r["only_disk"]))

    print("[5] checksum 覆盖统计")
    c = res["checksum"]
    check("总 4 条、空 3 条", c["total"] == 4 and c["missing"] == 3, str(c))

    print("[6] 补哈希：只补空值、大小不符/缺失一律跳过")
    out = ld.fill_missing_checksums(base, limit=0, log=lambda *_: None)
    check("补成 1 条", out["updated"] == 1, str(out))
    check(" skipped_missing=1（丢了的）", out["skipped_missing"] == 1, str(out))
    check("skipped_changed=1（丙剧大小不符）", out["skipped_changed"] == 1, str(out))
    want = hashlib.sha256(a.read_bytes()).hexdigest()

    def q(sql: str):
        con = sqlite3.connect(base / "library.db")
        try:
            return con.execute(sql).fetchone()
        finally:
            con.close()

    got = q("select checksum, checksum_algorithm from file_record where id='f1'")
    check("写进去的是真 SHA-256", got and got[0] == want and got[1] == "sha256", str(got))
    keep = q("select checksum from file_record where id='f4'")[0]
    check("已有哈希的条目没被改", keep == "deadbeef", str(keep))

    print("[7] 再跑一次：没有空值就不该再补")
    again = ld.fill_missing_checksums(base, limit=0, log=lambda *_: None)
    check("第二次补 0 条", again["updated"] == 0, str(again))

    print("[8] 报告能渲染")
    text = ld.render_diff(ld.build_diff(base, cfg))
    check("有差集小标题", "### 有文件依据的记录 vs 磁盘" in text)
    check("写清 A−B / B−A 数字", "账本有、磁盘没有（A−B）：1" in text, text[:200])
    check("有 checksum 一节", "### checksum 覆盖" in text)
    check("没有反斜杠转义残留", "\\(" not in text)

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
