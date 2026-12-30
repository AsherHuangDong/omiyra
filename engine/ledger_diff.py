# -*- coding: utf-8 -*-
"""账本 ↔ 磁盘双向差集与 checksum 体检（只读为主，补哈希是显式写操作）。

`engine/audit.py` 管的是「清单 vs 库 vs 实际文件」的一致性；这个模块只回答审计补强
那一层要的问题，证据按 **L1 记录 / L2 文件 / L3 内容** 三层分开（口径见
`docs/evidence-schema.md`）：

1. **L1 记录层**：`episode` 表里 `verified=1` 的行才算「有文件依据」；`verified<>1`
   的是按集数推算（estimate / log 回溯），只列证据、**绝不进入文件差集**。
2. **L2 文件层**：文件差集只比 `file_record` 与磁盘实际文件（A−B / B−A）。
   L1 的推算记录不参与这一层。
3. **L3 内容层**：`file_record` 的 checksum 覆盖情况；按需补算，默认不写装机库，
   写入一律走 sqlite backup 副本（断点续跑的检查点也在副本里）。

口径约定：
- 路径比较用 `normcase(abspath)`，Windows 不区分大小写。
- 磁盘侧只扫清单里出现过的 `output_dir`（不递归进子目录，子目录是别的条目自己的
  output_dir），并跳过 `.tmp/.part/.building` 这类半成品。
- 不探测时长、不解码、不改清单、不动视频、不删账本差异。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

VIDEO_EXT = {
    ".mp4", ".mkv", ".avi", ".mov", ".flv", ".ts", ".m4v", ".webm", ".wmv", ".rmvb",
}
TEMP_SUFFIX = (".tmp", ".part", ".building", ".download", ".crdownload")

# 一次最多补几条 checksum。163 条 × 平均 3 GB 是 500 GB —— 不设上限就等于
# 「一条命令读掉半块盘」。默认 10 条，跑完再跑一次接着补，进度记在进度文件里。
DEFAULT_BATCH = 10
PROGRESS_SCHEMA = 1

# ---------------------------------------------------------------------------
# 统一状态码（docs/evidence-schema.md 是口径来源；这里只做枚举，不引共享运行时）
# ---------------------------------------------------------------------------

L1_RECORD_VERIFIED = "L1_RECORD_VERIFIED"   # episode.verified=1，有文件依据
L1_RECORD_ESTIMATE = "L1_RECORD_ESTIMATE"   # episode.verified<>1，按集数推算

L2_FILE_MATCHED = "L2_FILE_MATCHED"          # 账本索引与磁盘两边都有
L2_FILE_ONLY_LEDGER = "L2_FILE_ONLY_LEDGER"  # 索引有、磁盘没有（A−B）
L2_FILE_ONLY_DISK = "L2_FILE_ONLY_DISK"      # 磁盘有、索引没有（B−A）

L3_CONTENT_HASHED = "L3_CONTENT_HASHED"          # checksum 非空
L3_CONTENT_HASH_MISSING = "L3_CONTENT_HASH_MISSING"  # checksum 为空
L3_CONTENT_SIZE_MISMATCH = "L3_CONTENT_SIZE_MISMATCH"  # 索引字节与磁盘实际不符
L3_CONTENT_UNREADABLE = "L3_CONTENT_UNREADABLE"    # 读不了 / 计算期间大小变动

LAYER_CODES = {
    "L1": (L1_RECORD_VERIFIED, L1_RECORD_ESTIMATE),
    "L2": (L2_FILE_MATCHED, L2_FILE_ONLY_LEDGER, L2_FILE_ONLY_DISK),
    "L3": (L3_CONTENT_HASHED, L3_CONTENT_HASH_MISSING,
           L3_CONTENT_SIZE_MISMATCH, L3_CONTENT_UNREADABLE),
}

EVIDENCE_SCHEMA_VERSION = "1.0"
TOOL_NAME = "omiyra-audit"


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def db_path(root: Path) -> Path:
    return Path(root) / "library.db"


def work_copy_path(root: Path) -> Path:
    """checksum 补算的持久化工作副本（断点续跑检查点），不写装机库。"""
    return Path(root) / ".work" / "audit_checksum" / "library.db"


def progress_path(root: Path) -> Path:
    """进度文件：就在工作副本旁边，记「哪些行已经算完了、算的是哪个哈希」。

    为什么副本里已经有 checksum 还要单独记一份：副本可能被 `--fresh-copy` 重新
    从装机库复制（哈希又变空），也可能被删掉。有进度文件就能把算过的哈希直接
    搬回去，不必二次读那几个 GB ——「已完成的行绝不重算」这句承诺靠它兜底。
    它落在 `<数据目录>\\.work\\` 下，不进装机库、也不进 `library.db`。
    """
    return Path(root) / ".work" / "audit_checksum" / "progress.json"


def load_progress(root: Path) -> dict:
    """读进度文件；没有/坏了都返回空结构（打断点不该因为一个坏 json 就停）。"""
    path = progress_path(root)
    blank = {"schema": PROGRESS_SCHEMA, "root": str(root), "total": 0,
             "done": {}, "batches": [], "updated_at": ""}
    if not path.exists():
        return blank
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return blank
    if not isinstance(data, dict):
        return blank
    done = data.get("done")
    data["done"] = done if isinstance(done, dict) else {}
    batches = data.get("batches")
    data["batches"] = batches if isinstance(batches, list) else []
    data.setdefault("schema", PROGRESS_SCHEMA)
    data.setdefault("total", 0)
    data.setdefault("root", str(root))
    data.setdefault("updated_at", "")
    return data


def save_progress(root: Path, progress: dict) -> Path:
    """原子写进度文件（先写 .tmp 再 replace），避免中断留下半个 json。"""
    path = progress_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    progress["schema"] = PROGRESS_SCHEMA
    progress["root"] = str(root)
    progress["updated_at"] = datetime.now().isoformat(timespec="seconds")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(progress, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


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


def open_working_copy(root: Path, fresh: bool = False) -> sqlite3.Connection:
    """用 backup API 把装机库复制到持久化工作副本，在副本上读写。

    - 副本不存在（或 `fresh=True`）时从装机库重新 backup 一份；已存在则沿用——
      已算过的 checksum 留在副本里，中断后重跑只补剩余。
    - 装机库本身只读打开，本函数及后续写入都不会碰它。
    """
    work = work_copy_path(root)
    work.parent.mkdir(parents=True, exist_ok=True)
    src = db_path(root)
    if fresh or not work.exists():
        src_con = sqlite3.connect("file:" + str(src) + "?mode=ro", uri=True, timeout=5)
        try:
            dst = sqlite3.connect(str(work), timeout=15)
            try:
                src_con.backup(dst)
            finally:
                dst.close()
        finally:
            src_con.close()
    con = sqlite3.connect(str(work), timeout=15)
    con.row_factory = sqlite3.Row
    return con


def run_metadata(root: Path, *, probe: bool, tool_version: str = "",
                 extra: dict | None = None) -> dict:
    """本次运行的元信息（不含任何账本结论；两次审计的 diff 只比对 layers/evidence）。"""
    meta = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "tool_version": tool_version,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "root": str(root),
        "probe": bool(probe),
        "python": sys.version.split()[0],
        "platform": sys.platform,
    }
    if extra:
        meta.update(extra)
    return meta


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
    # L1 按来源拆分：merge / log / estimate 各多少行
    by_source = {}
    for row in q(
        "select coalesce(source,'') source, verified, count(*) n from episode "
        "group by coalesce(source,''), verified"
    ):
        by_source.setdefault(row["source"] or "(空)", {})
        by_source[row["source"] or "(空)"]["verified" if row["verified"] == 1 else "estimate"] = row["n"]
    stats["episode_by_source"] = by_source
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


def _diff(a: dict, b: dict) -> dict:
    only_a = sorted(set(a) - set(b))
    only_b = sorted(set(b) - set(a))
    both = sorted(set(a) & set(b))
    return {"only_ledger": only_a, "only_disk": only_b, "matched": both}


def build_diff(root: Path, cfg: dict, *, probe: bool = False,
               tool_version: str = "") -> dict:
    con = connect(root, readonly=True)
    try:
        stats = ledger_stats(con)
        sets = ledger_sets(con)
        checks = checksum_status(con)
        record_rows = con.execute(
            "select file_path, size_bytes, checksum, checksum_algorithm from file_record"
        ).fetchall()
    finally:
        con.close()

    disk = disk_files(cfg)
    disk_map = disk["files"]

    # L1 交叉核对：有文件依据的记录指向的文件在不在磁盘上（不是文件差集）
    verified_vs_disk = _diff(sets["verified"], disk_map)
    # L2 文件差集：只比 file_record 与磁盘实际
    record_vs_disk = _diff(sets["file_record"], disk_map)
    estimate_not_file = [p for p in sets["estimate"] if p not in sets["verified"]]

    # L3：逐行 checksum 状态
    l3 = []
    for row in record_rows:
        p = _norm(row["file_path"])
        digest = row["checksum"]
        hashed = digest is not None and str(digest).strip() != ""
        size_ok = p not in disk_map or disk_map[p] == int(row["size_bytes"] or 0)
        if hashed:
            code = L3_CONTENT_HASHED if size_ok else L3_CONTENT_SIZE_MISMATCH
        else:
            code = L3_CONTENT_HASH_MISSING if size_ok else L3_CONTENT_SIZE_MISMATCH
        l3.append({"layer": "L3", "code": code, "subject": p,
                   "detail": {"size_ledger": int(row["size_bytes"] or 0),
                              "size_disk": disk_map.get(p),
                              "algorithm": row["checksum_algorithm"] if hashed else None}})

    layers = {
        "l1_ledger": {
            "episode_rows": stats["episode_rows"],
            "verified": stats["episode_verified"],
            "estimate": stats["episode_estimate"],
            "verified_paths": stats["episode_verified_paths"],
            "estimate_paths": len(sets["estimate"]),
            "by_source": stats["episode_by_source"],
            "paths": {"verified": sorted(sets["verified"]),
                      "estimate": sorted(sets["estimate"])},
        },
        "l2_files": {
            "record_vs_disk": record_vs_disk,
            "disk": {"count": len(disk_map), "bytes": sum(disk_map.values())},
            "note": "文件差集只比 file_record 与磁盘实际；L1 推算记录不参与本层",
        },
        "l3_content": {
            "total": checks["total"],
            "hashed": checks["total"] - checks["missing"],
            "missing": checks["missing"],
            "missing_bytes": checks["missing_bytes"],
            "algorithms": checks["algorithms"],
        },
    }

    evidence: list[dict] = []
    for p, n in sorted(sets["verified"].items()):
        evidence.append({"layer": "L1", "code": L1_RECORD_VERIFIED,
                         "subject": p, "detail": {"episode_rows": n}})
    for p, n in sorted(sets["estimate"].items()):
        evidence.append({"layer": "L1", "code": L1_RECORD_ESTIMATE,
                         "subject": p, "detail": {"episode_rows": n}})
    for p in record_vs_disk["matched"]:
        evidence.append({"layer": "L2", "code": L2_FILE_MATCHED, "subject": p,
                         "detail": {"size_ledger": sets["file_record"][p],
                                    "size_disk": disk_map[p]}})
    for p in record_vs_disk["only_ledger"]:
        evidence.append({"layer": "L2", "code": L2_FILE_ONLY_LEDGER, "subject": p,
                         "detail": {"size_ledger": sets["file_record"][p], "size_disk": None}})
    for p in record_vs_disk["only_disk"]:
        evidence.append({"layer": "L2", "code": L2_FILE_ONLY_DISK, "subject": p,
                         "detail": {"size_ledger": None, "size_disk": disk_map[p]}})
    evidence.extend(l3)

    return {
        "metadata": run_metadata(root, probe=probe, tool_version=tool_version),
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
        "layers": layers,
        "evidence": evidence,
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


def _counts(root: Path, readonly: bool) -> dict:
    """库里 checksum 的三个人数：总行数、已算、待算。readonly=True 读装机库本身。"""
    con = connect(root, readonly=readonly)
    try:
        total = con.execute("select count(*) from file_record").fetchone()[0]
        hashed = con.execute(
            "select count(*) from file_record where checksum is not null and checksum<>''"
        ).fetchone()[0]
        pending = con.execute(
            "select count(*) from file_record where checksum is null or checksum=''"
        ).fetchone()[0]
    finally:
        con.close()
    return {"total": total, "hashed": hashed, "pending": pending}


def fill_missing_checksums(root: Path, limit: int = 0, batch: int = 0,
                           log=print, con: sqlite3.Connection | None = None,
                           fresh_copy: bool = False, dry_run: bool = False) -> dict:
    """给 checksum 为空的 file_record 补 SHA-256（写在工作副本上，不碰装机库）。

    严格限制（一条不满足就跳过该条，不影响其它条）：
    - 只处理空 checksum；已有 checksum 绝不重算；
    - 算前文件必须存在；算后文件大小必须与算前一致；
    - 索引字节与磁盘实际不符的先别写哈希，留给人看。

    批量与续跑：
    - `batch`：本次最多补几条；不传（0）按 `DEFAULT_BATCH`（10 条），
      **默认值就是"别一口气读掉半个盘"**。显式 `batch=-1` 才是不限。
    - `limit`：兼容旧调用的上限，>0 时优先于 `batch`。
    - `dry_run`：只报数不算（读装机库本身，不建工作副本、不写任何文件）。
    - 进度文件 `progress.json`（工作副本旁）记着「已完成清单」：
      副本被重建/删掉后，算过的哈希直接搬回去，**绝不二次读那几个 GB**。
    """
    started = time.time()
    if dry_run:
        cnt = _counts(root, readonly=True)
        cap_hint = limit if limit > 0 else (batch if batch > 0 else DEFAULT_BATCH)
        cap_hint = cnt["pending"] if cap_hint < 0 else min(cap_hint, cnt["pending"])
        log(f"  [dry-run] 总 {cnt['total']} 条：已算 {cnt['hashed']} 条、待算 {cnt['pending']} 条；"
            f"按当前参数本次会补 {cap_hint} 条（一条都没算，没建工作副本）")
        return {"dry_run": True, "updated": 0, "bytes": 0, "elapsed_sec": 0.0,
                "total": cnt["total"], "already_done": cnt["hashed"],
                "pending": cnt["pending"], "plan": cap_hint, "reused": 0,
                "skipped_missing": 0, "skipped_changed": 0, "skipped_error": 0,
                "remaining": cnt["pending"], "work_copy": str(work_copy_path(root)),
                "progress": str(progress_path(root)), "details": []}

    own = con is None
    if con is None:
        con = open_working_copy(root, fresh=fresh_copy)
    progress = load_progress(root)
    done_map = progress["done"]

    result = {"updated": 0, "skipped_missing": 0, "skipped_changed": 0,
              "skipped_error": 0, "bytes": 0, "details": [],
              "batch": batch, "remaining": 0, "work_copy": str(work_copy_path(root)),
              "progress": str(progress_path(root)), "reused": 0,
              "total": 0, "already_done": 0, "dry_run": False}
    try:
        total_rows = con.execute("select count(*) from file_record").fetchone()[0]
        already = con.execute(
            "select count(*) from file_record where checksum is not null and checksum<>''"
        ).fetchone()[0]
        result["total"] = total_rows
        result["already_done"] = already
        progress["total"] = total_rows

        rows = con.execute(
            "select id, file_path, size_bytes from file_record "
            "where checksum is null or checksum='' order by file_path"
        ).fetchall()
        pending = len(rows)
        cap = limit if limit > 0 else (batch if batch > 0 else DEFAULT_BATCH)
        cap = pending if cap < 0 else min(cap, pending)
        # 「已完成 N/163、本次补 M 条」这句是验收口径，别改词
        log(f"  已完成 {already}/{total_rows}、本次补 {cap} 条"
            f"（待算 {pending} 条；工作副本：{work_copy_path(root)}）")
        processed = 0
        for row in rows:
            if processed >= cap:
                break
            processed += 1
            path = Path(str(row["file_path"]))
            norm = _norm(str(row["file_path"]))
            known = done_map.get(norm) if isinstance(done_map, dict) else None
            if not path.exists():
                result["skipped_missing"] += 1
                log(f"  [{processed}/{cap}] ! 文件不存在，跳过：{path}")
                continue
            try:
                disk_size = path.stat().st_size
            except OSError as exc:
                result["skipped_error"] += 1
                log(f"  [{processed}/{cap}] ! 读不了，跳过：{path}（{exc}）")
                continue
            ledger_size = int(row["size_bytes"] or 0)
            # 进度文件里记过、且字节数对得上 → 直接搬哈希，不再读文件
            if (isinstance(known, dict) and known.get("sha256")
                    and int(known.get("size") or -1) == disk_size
                    and (not ledger_size or ledger_size == disk_size)):
                con.execute(
                    "update file_record set checksum=?, checksum_algorithm='sha256', "
                    "last_verified_at=datetime('now','localtime') "
                    "where id=? and (checksum is null or checksum='')",
                    (known["sha256"], row["id"]),
                )
                con.commit()
                result["reused"] += 1
                log(f"  [{processed}/{cap}] = 复用进度里已算的哈希（没再读文件）：{path.name}")
                continue
            try:
                before = path.stat().st_size
                digest = sha256_file(path)
                after = path.stat().st_size
            except OSError as exc:
                result["skipped_error"] += 1
                log(f"  [{processed}/{cap}] ! 读不了，跳过：{path}（{exc}）")
                continue
            if before != after:
                result["skipped_changed"] += 1
                log(f"  [{processed}/{cap}] ! 计算期间文件大小变了，跳过：{path}")
                continue
            if row["size_bytes"] and int(row["size_bytes"]) != after:
                # 索引记的字节与实际不符，先别写哈希，留给人看
                result["skipped_changed"] += 1
                log(f"  [{processed}/{cap}] ! 索引字节与实际不符（{row['size_bytes']} vs {after}），跳过：{path}")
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
            # 每算完一条就落进度：中途 Ctrl+C / 断网也只丢最后一条
            done_map[norm] = {"sha256": digest, "size": after,
                              "at": datetime.now().isoformat(timespec="seconds")}
            progress["done"] = done_map
            save_progress(root, progress)
            log(f"  [{processed}/{cap}] + {path.name}  {after/1048576:.1f} MB  {digest[:16]}…")
        # 剩余 = 副本里仍然空 checksum 的行数（含本轮跳过的，它们仍待处理）
        result["remaining"] = con.execute(
            "select count(*) from file_record where checksum is null or checksum=''"
        ).fetchone()[0]
    finally:
        if own:
            con.close()
    progress["done"] = done_map
    progress["total"] = result["total"]
    progress.setdefault("batches", []).append({
        "at": datetime.now().isoformat(timespec="seconds"),
        "updated": result["updated"], "reused": result["reused"],
        "remaining": result["remaining"], "batch": batch or DEFAULT_BATCH,
    })
    save_progress(root, progress)
    result["elapsed_sec"] = round(time.time() - started, 1)
    return result


def render_diff(res: dict, max_list: int = 12) -> str:
    s = res["stats"]
    c = res["checksum"]
    d = res["disk"]
    v = res["verified_vs_disk"]
    r = res["record_vs_disk"]
    layers = res.get("layers") or {}
    l1 = layers.get("l1_ledger") or {}
    l3 = layers.get("l3_content") or {}
    lines = []
    lines.append("## 账本 ↔ 磁盘双向差集（只读 · 三层证据口径）")
    lines.append("")
    lines.append(f"- 数据目录：`{res['root']}`")
    lines.append("")
    lines.append("### L1 账本记录层（episode）")
    lines.append(f"- episode 共 {s['episode_rows']} 行：有文件依据（verified=1）{l1.get('verified', s['episode_verified'])}，"
                 f"仅推算（verified<>1）{l1.get('estimate', s['episode_estimate'])}；"
                 f"涉及文件 {s['episode_verified_paths']} 个")
    if l1.get("by_source"):
        src_desc = "；".join(
            f"{src}：依据 {v.get('verified', 0)} / 推算 {v.get('estimate', 0)}"
            for src, v in sorted(l1["by_source"].items())
        )
        lines.append(f"- 按来源：{src_desc}")
    lines.append("- 推算记录只列证据，不进入下面的文件差集。")
    lines.append("")
    lines.append("### L2 文件层（file_record vs 磁盘）")
    lines.append(f"- 账本：file_record {s['file_record_rows']} 行，合计 {s['file_record_bytes']/2**30:.1f} GB")
    lines.append(f"- 磁盘：{d['count']} 个成片文件，合计 {d['bytes']/2**30:.1f} GB")
    if d["unreadable_dirs"]:
        lines.append(f"- 读不了的目录：{len(d['unreadable_dirs'])}（" + "；".join(d["unreadable_dirs"][:3]) + "）")
    lines.append(f"- 两边都有：{len(r['matched'])}；账本独有（A−B）：{len(r['only_ledger'])}；"
                 f"磁盘独有（B−A）：{len(r['only_disk'])}")
    for p in r["only_ledger"][:max_list]:
        lines.append(f"  - 索引有、磁盘没有：{p}")
    for p in r["only_disk"][:max_list]:
        lines.append(f"  - 磁盘有、索引没有：{p}")
    lines.append("")
    # 兼容旧标题：有文件依据的记录指向磁盘的交叉核对（不是 L2 文件差集）
    lines.append("### 有文件依据的记录 vs 磁盘（L1 交叉核对）")
    lines.append(f"- 两边都有：{len(v['matched'])}")
    lines.append(f"- 账本有、磁盘没有（A−B）：{len(v['only_ledger'])}")
    lines.append(f"- 磁盘有、账本没有（B−A）：{len(v['only_disk'])}")
    for p in v["only_ledger"][:max_list]:
        lines.append(f"  - 只在账本：{p}")
    for p in v["only_disk"][:max_list]:
        lines.append(f"  - 只在磁盘：{p}")
    lines.append("")
    lines.append("### L3 内容层（checksum 覆盖）")
    lines.append(f"- 有 checksum：{l3.get('hashed', c['total'] - c['missing'])} / {c['total']}，"
                 f"空 {l3.get('missing', c['missing'])} 条（{l3.get('missing_bytes', c['missing_bytes'])/2**30:.1f} GB）")
    lines.append(f"- 算法：{'、'.join(c['algorithms']) or '（还没有任何一条算过）'}")
    est = len(res["estimate_only_paths"])
    if est:
        lines.append(f"- 仅有推算记录的文件 {est} 个（estimate 不参与文件差集）：")
        for p in res["estimate_only_paths"][:max_list]:
            lines.append(f"  - {p}")
    lines.append("")
    return "\n".join(lines)
