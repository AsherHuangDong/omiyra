# -*- coding: utf-8 -*-
"""账本 ↔ 磁盘双向差集与 checksum 体检（只读为主，补哈希是显式写操作）。

`engine/audit.py` 管的是「清单 vs 库 vs 实际文件」的一致性；这个模块只回答两个
新问题，都是审计补强那一层要的东西：

1. **账本里的文件与磁盘上的文件，谁多谁少**（`A - B` / `B - A`）。
   注意：`episode` 里 `verified=0` 的是「按集数推算」的记录（旧成片按集数均分），
   它们没有真实文件依据，不能直接参与文件差集，必须单独数列。
2. **file_record 的 checksum 覆盖情况**，以及按需补算：默认不写库，
   `fill_missing_checksums()` 只在显式调用时按条补，且只补空值、算前算后都校验大小。

口径约定：
- 路径比较用 `normcase(abspath)`，Windows 不区分大小写。
- 磁盘侧只扫清单里出现过的 `output_dir`（不递归进子目录，子目录是别的条目自己的
  output_dir），并跳过 `.tmp/.part/.building` 这类半成品。
- 不探测时长、不解码、不改清单、不动视频。
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from pathlib import Path

VIDEO_EXT = {
    ".mp4", ".mkv", ".avi", ".mov", ".flv", ".ts", ".m4v", ".webm", ".wmv", ".rmvb",
}
TEMP_SUFFIX = (".tmp", ".part", ".building", ".download", ".crdownload")


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def db_path(root: Path) -> Path:
    return Path(root) / "library.db"


def connect(root: Path, readonly: bool = True) -> sqlite3.Connection:
    path = db_path(root)
    if not path.exists():
        raise FileNotFoundError(f"找不到索引库：{path}")
    if readonly:
        con = sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True, timeout=5)
    else:
        con = sqlite3.connect(str(path), timeout=15)
    con.row_factory = sqlite3.Row
    return con


def ledger_stats(con: sqlite3.Connection) -> dict:
    q = con.execute
    stats = {
        "episode_rows": q("select count(*) from episode").fetchone()[0],
        "episode_verified": q("select count(*) from episode where verified=1").fetchone()[0],
        "episode_estimate": q("select count(*) from episode where verified<>1").fetchone()[0],
        "episode_with_path": q("select count(*) from episode where file_path is not null and file_path<>''").fetchone()[0],
        "file_record_rows": q("select count(*) from file_record").fetchone()[0],
        "file_record_bytes": q("select coalesce(sum(size_bytes),0) from file_record").fetchone()[0],
        "asset_rows": q("select count(*) from asset").fetchone()[0],
    }
    stats["episode_verified_paths"] = q(
        "select count(distinct lower(file_path)) from episode "
        "where verified=1 and file_path is not null and file_path<>''"
    ).fetchone()[0]
    return stats


def disk_files(cfg: dict) -> dict:
    """扫清单里出现过的 output_dir，返回 {path_key: size_bytes}。"""
    dirs = set()
    for item in cfg.get("items") or []:
        d = str(item.get("output_dir") or "").strip()
        if d:
            dirs.add(d)
        mf = str(item.get("merged_file") or "").strip()
        if mf:
            dirs.add(str(Path(mf).parent))
    out: dict[str, int] = {}
    unreadable: list[str] = []
    for d in sorted(dirs):
        try:
            with os.scandir(d) as it:
                for entry in it:
                    try:
                        if not entry.is_file():
                            continue
                        name = entry.name.lower()
                        if Path(name).suffix not in VIDEO_EXT:
                            continue
                        if name.endswith(TEMP_SUFFIX):
                            continue
                        out[_norm(entry.path)] = entry.stat().st_size
                    except OSError:
                        continue
        except OSError as exc:
            unreadable.append(f"{d}（{exc.strerror or exc}）")
    result = {"files": out, "unreadable_dirs": unreadable}
    return result


def ledger_sets(con: sqlite3.Connection) -> dict:
    """账本侧的两个集合：有文件依据的记录（verified）与只有推算的（estimate）。"""
    verified: dict[str, int] = {}
    for row in con.execute(
        "select file_path, count(*) as n from episode "
        "where verified=1 and file_path is not null and file_path<>'' "
        "group by lower(file_path)"
    ):
        verified[_norm(row["file_path"])] = row["n"]
    estimate: dict[str, int] = {}
    for row in con.execute(
        "select file_path, count(*) as n from episode "
        "where (verified is null or verified<>1) and file_path is not null and file_path<>'' "
        "group by lower(file_path)"
    ):
        estimate[_norm(row["file_path"])] = row["n"]
    records: dict[str, int] = {}
    for row in con.execute("select file_path, size_bytes from file_record"):
        records[_norm(row["file_path"])] = int(row["size_bytes"] or 0)
    return {"verified": verified, "estimate": estimate, "file_record": records}


def build_diff(root: Path, cfg: dict) -> dict:
    con = connect(root, readonly=True)
    try:
        stats = ledger_stats(con)
        sets = ledger_sets(con)
        checks = checksum_status(con)
    finally:
        con.close()

    disk = disk_files(cfg)
    disk_map = disk["files"]

    def diff(a: dict, b: dict) -> dict:
        only_a = sorted(set(a) - set(b))
        only_b = sorted(set(b) - set(a))
        both = sorted(set(a) & set(b))
        return {"only_ledger": only_a, "only_disk": only_b, "matched": both}

    verified_vs_disk = diff(sets["verified"], disk_map)
    record_vs_disk = diff(sets["file_record"], disk_map)
    estimate_not_file = [
        p for p in sets["estimate"] if p not in sets["verified"]
    ]

    return {
        "root": str(root),
        "stats": stats,
        "checksum": checks,
        "disk": {"count": len(disk_map), "bytes": sum(disk_map.values()),
                 "unreadable_dirs": disk["unreadable_dirs"]},
        "verified_vs_disk": verified_vs_disk,
        "record_vs_disk": record_vs_disk,
        "estimate_only_paths": sorted(estimate_not_file),
        "verified_file_sizes": sets["verified"],
        "disk_map": disk_map,
    }


def checksum_status(con: sqlite3.Connection) -> dict:
    row = con.execute(
        "select count(*) as total, "
        "sum(case when checksum is null or checksum='' then 1 else 0 end) as missing, "
        "coalesce(sum(case when checksum is null or checksum='' then size_bytes else 0 end),0) as missing_bytes "
        "from file_record"
    ).fetchone()
    return {
        "total": row["total"] or 0,
        "missing": row["missing"] or 0,
        "missing_bytes": row["missing_bytes"] or 0,
        "algorithms": [r[0] for r in con.execute(
            "select distinct checksum_algorithm from file_record where checksum_algorithm is not null"
        )],
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fill_missing_checksums(root: Path, limit: int = 0, log=print) -> dict:
    """给 checksum 为空的 file_record 补 SHA-256。

    严格限制（一条不满足就跳过该条，不影响其它条）：
    只处理空 checksum；算前文件必须存在；算后文件大小必须与算前一致；已有 checksum 绝不重算。
    """
    started = time.time()
    con = connect(root, readonly=False)
    result = {"updated": 0, "skipped_missing": 0, "skipped_changed": 0,
              "skipped_error": 0, "bytes": 0, "details": []}
    try:
        rows = con.execute(
            "select id, file_path, size_bytes from file_record "
            "where checksum is null or checksum='' order by file_path"
        ).fetchall()
        if limit and limit > 0:
            rows = rows[:limit]
        for row in rows:
            path = Path(str(row["file_path"]))
            if not path.exists():
                result["skipped_missing"] += 1
                log(f"  ! 文件不存在，跳过：{path}")
                continue
            try:
                before = path.stat().st_size
                digest = sha256_file(path)
                after = path.stat().st_size
            except OSError as exc:
                result["skipped_error"] += 1
                log(f"  ! 读不了，跳过：{path}（{exc}）")
                continue
            if before != after:
                result["skipped_changed"] += 1
                log(f"  ! 计算期间文件大小变了，跳过：{path}")
                continue
            if row["size_bytes"] and int(row["size_bytes"]) != after:
                # 索引记的字节与实际不符，先别写哈希，留给人看
                result["skipped_changed"] += 1
                log(f"  ! 索引字节与实际不符（{row['size_bytes']} vs {after}），跳过：{path}")
                continue
            con.execute(
                "update file_record set checksum=?, checksum_algorithm='sha256', "
                "last_verified_at=datetime('now','localtime') where id=? and (checksum is null or checksum='')",
                (digest, row["id"]),
            )
            con.commit()
            result["updated"] += 1
            result["bytes"] += after
            result["details"].append({"path": str(path), "size": after, "sha256": digest})
            log(f"  + {path.name}  {after/1048576:.1f} MB  {digest[:16]}…")
    finally:
        con.close()
    result["elapsed_sec"] = round(time.time() - started, 1)
    return result


def render_diff(res: dict, max_list: int = 12) -> str:
    s = res["stats"]
    c = res["checksum"]
    d = res["disk"]
    v = res["verified_vs_disk"]
    r = res["record_vs_disk"]
    lines = []
    lines.append("## 账本 ↔ 磁盘双向差集（只读）")
    lines.append("")
    lines.append(f"- 数据目录：`{res['root']}`")
    lines.append(f"- 账本：episode {s['episode_rows']} 行（有文件依据 {s['episode_verified']}，"
                 f"仅推算 {s['episode_estimate']}，涉及文件 {s['episode_verified_paths']} 个）；"
                 f"file_record {s['file_record_rows']} 行，合计 {s['file_record_bytes']/2**30:.1f} GB")
    lines.append(f"- 磁盘：{d['count']} 个成片文件，合计 {d['bytes']/2**30:.1f} GB")
    if d["unreadable_dirs"]:
        lines.append(f"- 读不了的目录：{len(d['unreadable_dirs'])}（" + "；".join(d["unreadable_dirs"][:3]) + "）")
    lines.append("")
    lines.append("### 有文件依据的记录 vs 磁盘")
    lines.append(f"- 两边都有：{len(v['matched'])}")
    lines.append(f"- 账本有、磁盘没有（A−B）：{len(v['only_ledger'])}")
    lines.append(f"- 磁盘有、账本没有（B−A）：{len(v['only_disk'])}")
    for p in v["only_ledger"][:max_list]:
        lines.append(f"  - 只在账本：{p}")
    for p in v["only_disk"][:max_list]:
        lines.append(f"  - 只在磁盘：{p}")
    lines.append("")
    lines.append("### file_record vs 磁盘（索引口径）")
    lines.append(f"- 两边都有：{len(r['matched'])}；账本独有：{len(r['only_ledger'])}；磁盘独有：{len(r['only_disk'])}")
    for p in r["only_ledger"][:max_list]:
        lines.append(f"  - 索引有、磁盘没有：{p}")
    for p in r["only_disk"][:max_list]:
        lines.append(f"  - 磁盘有、索引没有：{p}")
    lines.append("")
    lines.append("### checksum 覆盖")
    lines.append(f"- 有 checksum：{c['total'] - c['missing']} / {c['total']}，"
                 f"空 {c['missing']} 条（{c['missing_bytes']/2**30:.1f} GB）")
    lines.append(f"- 算法：{'、'.join(c['algorithms']) or '（还没有任何一条算过）'}")
    est = len(res["estimate_only_paths"])
    if est:
        lines.append(f"- 仅有推算记录的文件 {est} 个（estimate 不参与文件差集）：")
        for p in res["estimate_only_paths"][:max_list]:
            lines.append(f"  - {p}")
    lines.append("")
    return "\n".join(lines)
