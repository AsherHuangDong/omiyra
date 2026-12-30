# -*- coding: utf-8 -*-
"""账本 ↔ 磁盘双向差集与 checksum 补算的自测：造一份"什么都缺"的小库。

为什么要有这个测试：真实库跑出「账本独有 24、磁盘独有 3」时，必须能证明脚本真的
在比对，而不是空跑；补哈希也必须能证明「只补空值、算过的绝不重算、大小变了就不写」。

口径（docs/evidence-schema.md）：
- L1 记录层：episode.verified=1 才算有文件依据，其余是推算；
- L2 文件层：文件差集只比 file_record 与磁盘实际，推算记录不进差集；
- L3 内容层：checksum 覆盖；补算写在 backup 工作副本，装机库绝不被写。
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


def query(db: Path, sql: str):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchone()
    finally:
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

    print("[2] verified 集合与磁盘的双向差集（L1 交叉核对）")
    check("两边都有 1 个", len(v["matched"]) == 1, str(v["matched"]))
    check("账本独有 = 丢了的1-4", len(v["only_ledger"]) == 1
          and v["only_ledger"][0].endswith("丢了的1-4.mp4"), str(v["only_ledger"]))
    check("磁盘独有 = 乙剧 + 丙剧 + 丁剧", len(v["only_disk"]) == 3, str(v["only_disk"]))

    print("[3] estimate 记录不参与文件差集，但要单独列出")
    check("丙剧被列为“仅有推算”", any(p.endswith("丙剧1-3.mp4") for p in res["estimate_only_paths"]))
    check("甲剧不算推算", not any(p.endswith("甲剧1-2.mp4") for p in res["estimate_only_paths"]))
    check("账本行数口径", res["stats"]["episode_rows"] == 5 and res["stats"]["episode_verified"] == 3,
          str(res["stats"]))

    print("[4] L2 文件差集：只比 file_record")
    check("索引独有 1（丢了的）", len(r["only_ledger"]) == 1, str(r["only_ledger"]))
    check("磁盘独有 1（丁剧）", len(r["only_disk"]) == 1
          and r["only_disk"][0].endswith("丁剧1-1.mp4"), str(r["only_disk"]))
    # L2 差集只源自 file_record：推算 episode 行不参与构造差集（丙剧在索引里，所以进 L2 是对的）
    record_paths = {ld._norm(rec["path"]) for rec in records}
    ledger_side = set(r["matched"]) | set(r["only_ledger"])
    check("账本侧 L2 主体全部来自 file_record", ledger_side <= record_paths, str(sorted(ledger_side)))
    disk_side = set(r["only_disk"])
    check("磁盘独有主体来自磁盘扫描", all(p in res["disk_map"] for p in disk_side))
    # L1 推算清单与 L2 差集分列：推算路径单独列在 estimate_only_paths
    check("推算路径单列在 L1 清单", any(p.endswith("丙剧1-3.mp4") for p in res["estimate_only_paths"]))

    print("[5] 三层结构与 checksum 覆盖统计")
    layers = res["layers"]
    check("L1 计数 verified=3 / estimate=2",
          layers["l1_ledger"]["verified"] == 3 and layers["l1_ledger"]["estimate"] == 2,
          str(layers["l1_ledger"]))
    check("L3 总 4 条、空 3 条", layers["l3_content"]["total"] == 4
          and layers["l3_content"]["missing"] == 3, str(layers["l3_content"]))
    c = res["checksum"]
    check("checksum 总 4 条、空 3 条（兼容字段）", c["total"] == 4 and c["missing"] == 3, str(c))

    print("[6] 补哈希：只补空值、大小不符/缺失一律跳过；写在工作副本")
    out = ld.fill_missing_checksums(base, limit=0, log=lambda *_: None)
    check("补成 1 条", out["updated"] == 1, str(out))
    check("skipped_missing=1（丢了的）", out["skipped_missing"] == 1, str(out))
    check("skipped_changed=1（丙剧大小不符）", out["skipped_changed"] == 1, str(out))
    want = hashlib.sha256(a.read_bytes()).hexdigest()

    work = ld.work_copy_path(base)
    check("工作副本已生成", work.exists(), str(work))
    got = query(work, "select checksum, checksum_algorithm from file_record where id='f1'")
    check("副本里写进去的是真 SHA-256", got and got[0] == want and got[1] == "sha256", str(got))
    installed = query(base / "library.db", "select checksum from file_record where id='f1'")
    check("装机库 checksum 仍为空（未被写）", installed and installed[0] is None, str(installed))
    keep = query(work, "select checksum from file_record where id='f4'")[0]
    check("已有哈希的条目没被改", keep == "deadbeef", str(keep))

    print("[7] 再跑一次：没有可补的就不该再补（断点续跑）")
    again = ld.fill_missing_checksums(base, limit=0, log=lambda *_: None)
    check("第二次补 0 条", again["updated"] == 0, str(again))
    # 跳过的两条（文件不存在 / 大小不符）仍是空值，计入剩余
    check("副本剩余 2 条（跳过项仍待处理）", again["remaining"] == 2, str(again))

    print("[8] 报告能渲染")
    text = ld.render_diff(ld.build_diff(base, cfg))
    check("有 L1 小标题", "### L1 账本记录层（episode）" in text)
    check("有 L2 小标题", "### L2 文件层（file_record vs 磁盘）" in text)
    check("有 L3 小标题", "### L3 内容层（checksum 覆盖）" in text)
    check("写清 A−B / B−A 数字", "账本有、磁盘没有（A−B）：1" in text, text[:200])
    check("没有反斜杠转义残留", "\\(" not in text)

# ---- 分批 + 中断恢复：3 + 7 个文件，恢复成功率 100% -----------------------
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    lib = base / "库"
    lib.mkdir()
    files = [lib / f"剧{i}-1.mp4" for i in range(10)]
    for f in files:
        f.write_bytes(b"y" * 2048)
    records = [{"id": f"r{i}", "path": str(f), "size": 2048} for i, f in enumerate(files)]
    make_db(base, [{"path": str(f), "verified": True} for f in files], records)
    cfg = {"items": [{"name": "剧", "output_dir": str(lib), "merged_file": str(files[0])}]}

    print("[9] 分批：第一批 3 条")
    first = ld.fill_missing_checksums(base, batch=3, log=lambda *_: None)
    check("第一批补 3 条", first["updated"] == 3, str(first))
    check("第一批后剩余 7 条", first["remaining"] == 7, str(first))

    print("[10] 中断后恢复：第二批 7 条，剩余 0")
    second = ld.fill_missing_checksums(base, batch=7, log=lambda *_: None)
    check("第二批补 7 条", second["updated"] == 7, str(second))
    check("恢复后剩余 0 条", second["remaining"] == 0, str(second))

    work = ld.work_copy_path(base)
    done = query(work, "select count(*) from file_record where checksum is not null and checksum<>''")[0]
    check("10/10 全部有哈希（恢复成功率 100%）", done == 10, str(done))
    installed_left = query(base / "library.db",
                           "select count(*) from file_record where checksum is null or checksum=''")[0]
    check("装机库 10 条仍全空（隔离）", installed_left == 10, str(installed_left))

    print("[11] 同一份库连续两次审计：layers/evidence 差异为 0")
    r1 = ld.build_diff(base, cfg)
    r2 = ld.build_diff(base, cfg)
    def strip_meta(x):
        return {"layers": x["layers"], "evidence": x["evidence"]}
    check("两次审计结论一致", strip_meta(r1) == strip_meta(r2))

    print("[12] 证据条目状态码合法")
    codes = {e["code"] for e in r1["evidence"]}
    legal = {c for codes_ in ld.LAYER_CODES.values() for c in codes_}
    check("所有状态码都在枚举内", codes <= legal, str(sorted(codes)))
    l2 = [e for e in r1["evidence"] if e["layer"] == "L2"]
    check("L2 条目主体都来自 file_record",
          all(any(e["subject"] == p for p in r1["record_vs_disk"]["matched"]
                  + r1["record_vs_disk"]["only_ledger"] + r1["record_vs_disk"]["only_disk"])
              for e in l2))

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
