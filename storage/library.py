# -*- coding: utf-8 -*-
"""媒体库索引：扫磁盘 → 写 asset / file_record（P2.3 ~ P2.6）。

三条硬规则：
1. **磁盘是唯一真相**：扫描结果覆盖库里的状态，库不反过来改磁盘；
2. **只标状态不删记录**：文件不见了就标 `MISSING`，asset 与 file_record 都保留；
3. **扫描幂等**：同一批文件扫两次，第二次新增必须是 0。

复用而不是重写：视频扩展名用 `updater_core.VIDEO_EXTS`，剧名/集数解析用
`updater_core.parse_merged_file`（它背后是 VideoMerger 的 `parse_episode_number`）。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

from storage import database as db

DEFAULT_MAX_DEPTH = 2
PROBE_TIMEOUT = 15.0


def _core():
    """延迟导入，避免 storage 与引擎在导入期互相牵扯。"""
    import updater_core as core
    return core


def asset_id_for(title: str, season: int) -> str:
    raw = f"{title}|{int(season)}".encode("utf-8")
    return "lib-" + hashlib.sha1(raw).hexdigest()[:12]


def loose_asset_id(path_key: str) -> str:
    return "file-" + hashlib.sha1(path_key.encode("utf-8")).hexdigest()[:12]


def iter_video_files(root: Path, max_depth: int = DEFAULT_MAX_DEPTH) -> list[Path]:
    """按深度遍历视频文件。深度语义与 updater_core.scan_library 一致（0 = 只看本层）。"""
    core = _core()
    exts = set(getattr(core, "VIDEO_EXTS", {".mp4", ".mkv", ".mov", ".m4v", ".ts", ".webm", ".avi"}))
    out: list[Path] = []
    root = Path(root)
    if not root.exists():
        return out
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir():
                    if depth < max_depth:
                        stack.append((entry, depth + 1))
                elif entry.is_file() and entry.suffix.lower() in exts:
                    out.append(entry)
            except OSError:
                continue
    out.sort(key=lambda p: str(p).lower())
    return out


def _parse(path: Path) -> Optional[dict]:
    try:
        return _core().parse_merged_file(path)
    except Exception:            # 解析失败不影响入库，只是归到"散文件"
        return None


def existing_asset_ids(conn) -> dict[tuple[str, int], str]:
    return {(r["title"], int(r["season"])): r["id"] for r in conn.execute("SELECT id, title, season FROM asset")}


def scan_and_ingest(conn, root: Optional[Path] = None, log: Optional[Callable] = None,
                    max_depth: int = DEFAULT_MAX_DEPTH) -> dict:
    """扫描 root 并把结果写进库。返回统计报告。"""
    log = log or (lambda *a, **k: None)
    core = _core()
    if root is None:
        root = Path(core.load_config()["settings"].get("library_dir") or "")
    root = Path(root)
    started = time.time()
    files = iter_video_files(root, max_depth=max_depth)
    log(f"[媒体库] 目录 {root} 扫到 {len(files)} 个视频文件")

    known = existing_asset_ids(conn)
    asset_rows: dict[str, dict] = {}
    file_rows: list[dict] = []
    on_disk: set[str] = set()
    # 命中已有业务条目（迁移来的追更清单）时只提集数，绝不改写它的 kind / meta / 启停状态
    bump: dict[str, int] = {}

    for path in files:
        key = db.norm_key(path)
        on_disk.add(key)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        parsed = _parse(path)
        if parsed:
            title = str(parsed["name"])
            season = int(parsed["season"] or 1)
            known_aid = known.get((title, season))
            if known_aid:
                aid = known_aid
                bump[aid] = max(bump.get(aid, 0), int(parsed["end"]))
            else:
                aid = asset_id_for(title, season)
                row = asset_rows.get(aid)
                if row is None:
                    asset_rows[aid] = {
                        "id": aid, "title": title, "season": season, "media_type": "video",
                        "kind": "local", "have_upto": int(parsed["end"]),
                        "enabled": True, "status": "active",
                        "meta_json": json.dumps({"from": "library-scan",
                                                 "episodes": [parsed["start"], parsed["end"]]},
                                                ensure_ascii=False),
                    }
                else:
                    row["have_upto"] = max(row["have_upto"], int(parsed["end"]))
        else:
            title = path.stem
            # 文件名里没有集数区间：先看有没有同名同季的资产（同一部剧的"精华/合集"之类），
            # 有就挂上去；确实没有才单独建一条，标题取文件名。
            aid = known.get((title, 1))
            if not aid:
                for k, v in asset_rows.items():
                    if v["title"] == title and int(v["season"]) == 1:
                        aid = k
                        break
            if not aid:
                aid = loose_asset_id(key)
            if aid not in asset_rows and aid not in known.values():
                asset_rows[aid] = {
                    "id": aid, "title": title, "season": 1, "media_type": "video",
                    "kind": "local", "have_upto": 0, "enabled": True, "status": "active",
                    "meta_json": json.dumps({"from": "library-scan", "unparsed": True}, ensure_ascii=False),
                }
        file_rows.append({
            "id": "f-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16],
            "asset_id": aid,
            "file_path": str(path),
            "path_key": key,
            "filename": path.name,
            "extension": path.suffix.lower(),
            "size_bytes": size,
            "file_status": "OK",
        })

    before = {r["path_key"]: r["file_status"] for r in conn.execute("SELECT path_key, file_status FROM file_record")}

    db.upsert_assets_many(conn, asset_rows.values())
    if bump:
        ts = db.now_text()
        with conn:
            for aid, end in bump.items():
                conn.execute(
                    "UPDATE asset SET have_upto=MAX(have_upto, ?), updated_at=? WHERE id=?",
                    (int(end), ts, aid))
    # 写文件记录时已把磁盘上存在的文件状态复位成 OK（ON CONFLICT 分支），所以"复活"按快照统计
    db.upsert_files_many(conn, file_rows)
    revived = sum(1 for k in before if k in on_disk and before[k] == "MISSING")
    gone = [k for k in before if k not in on_disk]
    marked = db.mark_missing(conn, gone)
    pruned = prune_orphan_assets(conn)

    new_files = sum(1 for row in file_rows if row["path_key"] not in before)
    report = {
        "root": str(root),
        "files_on_disk": len(files),
        "files_new": new_files,
        "assets_written": len(asset_rows),
        "revived": revived,
        "marked_missing": marked,
        "pruned": pruned,
        "seconds": round(time.time() - started, 2),
    }
    log(f"[媒体库] 新增文件 {report['files_new']}，资产 {report['assets_written']}，"
        f"复活 {revived}，标缺失 {marked}，清理空壳 {pruned}，用时 {report['seconds']}s")
    return report


def sync_assets_from_watchlist(items: Iterable[dict], db_path=None,
                               log: Optional[Callable] = None) -> dict:
    """把追更清单的「剧名 / 季 / 本地集数 / 启停」写回索引库：清单是权威，库是它的投影。

    为什么要有：清单和库各自更新过集数，而库的扫描路径用的是 `MAX(have_upto, ?)`
    （只升不降），清单却能往下修（逐集对齐纠错），于是同一个条目会同时存在
    「清单 16 集 / 媒体库 15 集」两个数字；手动添加的条目还可能压根没进库。
    这里按清单整条覆盖（含往回修），并把缺失的补上；只写清单里出现的 id，
    绝不碰扫描出来的 `file-` / `lib-` 资产。
    """
    log = log or (lambda *a, **k: None)
    rows: list[dict] = []
    for it in items:
        aid = str(it.get("id") or "").strip()
        title = str(it.get("name") or "").strip()
        if not aid or not title:
            continue
        rows.append({
            "id": aid,
            "title": title,
            "season": int(it.get("season") or 1),
            "kind": it.get("kind") or "youzi",
            "have_upto": int(it.get("have_upto") or 0),
            "enabled": bool(it.get("enabled", True)),
            "source_id": it.get("source_id") or "",
        })
    if not rows:
        return {"written": 0, "inserted": 0, "updated": 0}

    conn = db.connect(Path(db_path) if db_path else None)
    try:
        before = {r["id"]: (int(r["have_upto"] or 0), r["title"], int(r["season"] or 1),
                            r["status"] or "active", r["media_type"] or "video")
                  for r in conn.execute("SELECT id, title, season, have_upto, status, media_type FROM asset")}
        inserted = updated = 0
        for r in rows:
            old = before.get(r["id"])
            if old is None:
                inserted += 1
            elif old[0] != r["have_upto"] or old[1] != r["title"] or old[2] != r["season"]:
                updated += 1
            # 已有的状态与媒体类型不归这里管，原样带回去，免得把 broken/ignored 冲掉
            r["status"] = old[3] if old else "active"
            r["media_type"] = old[4] if old else "video"
        db.upsert_assets_many(conn, rows)
    finally:
        conn.close()
    if inserted or updated:
        log(f"  索引库按清单对齐：改 {updated} 条、补 {inserted} 条")
    return {"written": len(rows), "inserted": inserted, "updated": updated}


def prune_orphan_assets(conn) -> int:
    """清掉扫描产生、但已经没有任何文件挂着的空壳资产（只动索引，不碰磁盘）。

    只删 `kind='local'` 且 id 以 `file-`/`lib-` 开头的空壳；迁移来的业务条目
    （youzi / telegram）即使没文件也不动——那是用户的追更清单。
    """
    with conn:
        cur = conn.execute(
            "DELETE FROM asset WHERE kind='local' AND (id LIKE 'file-%' OR id LIKE 'lib-%') "
            "AND NOT EXISTS (SELECT 1 FROM file_record f WHERE f.asset_id = asset.id)")
    return cur.rowcount


RECONCILE_EVERY = 5.0        # 秒：界面两次"按磁盘对账"之间的最小间隔


def reconcile_files(conn, log: Optional[Callable] = None, rename_claim: bool = True) -> dict:
    """按磁盘现状对账 `file_record`——**不重扫目录树**，每条记录只做一次 stat。

    为什么要有：`scan_and_ingest()` 只在手动「扫描索引」时对账，于是用户在资源管理器里
    改名、合并、删掉成片之后，库里的旧记录会一直以「● 正常」的样子挂在媒体库列表上
    （看到的是一部已经不存在的片子）。这里把对账搬到每次刷新页面的路径上：
    文件没了→`MISSING`，回来了→`OK`，大小变了就地更新。

    三步，全部只改索引、绝不碰磁盘：
    1. 存在性：stat 一遍，缺的标 `MISSING`、回来的复位 `OK`；
    2. 改名认领：同一目录里"同大小、同扩展名、新名字还没登记"的文件认成同一条记录
       （挪了个地方/改了名，不该变成"一条缺失 + 一条新增"）；
    3. 认领孤儿：`asset_id` 为空或指向不存在资产的文件记录（`record_verify()` 校验写下的
       合并成片就属于这种），按文件名解析出的剧名/季挂到已有资产上；没有就建一条本地资产。
       不给这一步，合并好的 1-N 成片会"在库里但不在任何条目下"，媒体库看不见它。
    """
    log = log or (lambda *a, **k: None)
    started = time.time()
    ts = db.now_text()
    rows = [dict(r) for r in conn.execute(
        "SELECT id, asset_id, file_path, path_key, filename, extension, size_bytes, file_status "
        "FROM file_record")]
    known = {str(r["path_key"] or "") for r in rows}

    keep: list[tuple[dict, int]] = []
    gone: list[dict] = []
    for r in rows:
        try:
            st = Path(str(r["file_path"] or "")).stat()
        except OSError:
            gone.append(r)
            continue
        keep.append((r, int(st.st_size)))

    revived = resized = renamed = missing = 0
    claimed_ids: set[str] = set()
    with conn:
        for r, size in keep:
            if r["file_status"] == "MISSING":
                revived += 1
                conn.execute(
                    "UPDATE file_record SET file_status='OK', size_bytes=?, last_verified_at=?, "
                    "updated_at=? WHERE id=?", (size, ts, ts, str(r["id"])))
            elif int(size) != int(r["size_bytes"] or 0):
                # 大小对不上：同名文件被换过内容，别让界面继续报旧体积
                resized += 1
                conn.execute("UPDATE file_record SET size_bytes=?, updated_at=? WHERE id=?",
                             (size, ts, str(r["id"])))

        if rename_claim and gone:
            listings: dict[str, list[tuple[Path, int]]] = {}
            for r in gone:
                old = Path(str(r["file_path"] or ""))
                size = int(r["size_bytes"] or 0)
                if size <= 0:
                    continue
                folder = str(old.parent).lower()
                if folder not in listings:
                    items: list[tuple[Path, int]] = []
                    with contextlib.suppress(OSError):
                        for entry in old.parent.iterdir():
                            with contextlib.suppress(OSError):
                                if entry.is_file():
                                    items.append((entry, int(entry.stat().st_size)))
                    listings[folder] = items
                hit = None
                for cand, csize in listings[folder]:
                    key = db.norm_key(cand)
                    if key in known or csize != size:
                        continue
                    if cand.suffix.lower() != old.suffix.lower():
                        continue
                    hit = cand
                    break
                if hit is None:
                    continue
                key = db.norm_key(hit)
                conn.execute(
                    "UPDATE file_record SET file_path=?, path_key=?, filename=?, extension=?, "
                    "size_bytes=?, file_status='OK', last_verified_at=?, updated_at=? WHERE id=?",
                    (str(hit), key, hit.name, hit.suffix.lower(), size, ts, ts, str(r["id"])))
                known.add(key)
                claimed_ids.add(str(r["id"]))
                renamed += 1

        for r in gone:
            if str(r["id"]) in claimed_ids or r["file_status"] == "MISSING":
                continue
            missing += 1
            conn.execute(
                "UPDATE file_record SET file_status='MISSING', last_verified_at=?, updated_at=? "
                "WHERE id=?", (ts, ts, str(r["id"])))

    # 认领孤儿记录：先修好状态再做，免得把刚标成 MISSING 的又挂到资产上当成"有片"
    orphans = [dict(x) for x in conn.execute(
        "SELECT id, asset_id, file_path FROM file_record "
        "WHERE asset_id IS NULL OR asset_id NOT IN (SELECT id FROM asset)")]
    adopted = 0
    if orphans:
        pairs = existing_asset_ids(conn)
        assets_have = {r["id"]: int(r["have_upto"] or 0)
                       for r in conn.execute("SELECT id, have_upto FROM asset")}
        bump: dict[str, int] = {}
        with conn:
            for r in orphans:
                path = Path(str(r["file_path"] or ""))
                parsed = _parse(path)
                if parsed:
                    title = str(parsed["name"])
                    season = int(parsed["season"] or 1)
                    aid = pairs.get((title, season)) or asset_id_for(title, season)
                    if aid not in assets_have:
                        db.upsert_asset(conn, {
                            "id": aid, "title": title, "season": season, "media_type": "video",
                            "kind": "local", "have_upto": int(parsed["end"]), "enabled": True,
                            "status": "active",
                            "meta_json": json.dumps({"from": "library-reconcile",
                                                     "episodes": [parsed["start"], parsed["end"]]},
                                                    ensure_ascii=False),
                        })
                        assets_have[aid] = int(parsed["end"])
                    pairs[(title, season)] = aid
                    bump[aid] = max(bump.get(aid, 0), int(parsed["end"]))
                else:
                    title = path.stem
                    aid = pairs.get((title, 1)) or loose_asset_id(db.norm_key(path))
                    if aid not in assets_have:
                        db.upsert_asset(conn, {
                            "id": aid, "title": title, "season": 1, "media_type": "video",
                            "kind": "local", "have_upto": 0, "enabled": True, "status": "active",
                            "meta_json": json.dumps({"from": "library-reconcile", "unparsed": True},
                                                    ensure_ascii=False),
                        })
                        assets_have[aid] = 0
                    pairs[(title, 1)] = aid
                conn.execute("UPDATE file_record SET asset_id=?, updated_at=? WHERE id=?",
                             (aid, ts, str(r["id"])))
                adopted += 1
            for aid, end in bump.items():
                if int(assets_have.get(aid, 0)) < int(end):
                    conn.execute("UPDATE asset SET have_upto=?, updated_at=? WHERE id=?",
                                 (int(end), ts, aid))

    pruned = prune_orphan_assets(conn)
    db.set_setting(conn, "library_reconciled_at", json.dumps(ts))
    rep = {
        "checked": len(rows),
        "present": len(keep),
        "missing": missing,
        "revived": revived,
        "resized": resized,
        "renamed": renamed,
        "adopted": adopted,
        "pruned": pruned,
        "at": ts,
        "seconds": round(time.time() - started, 2),
    }
    if missing or revived or resized or renamed or adopted or pruned:
        log(f"[媒体库] 按磁盘对账：新标缺失 {missing}、复活 {revived}、认出改名 {renamed}、"
            f"认领文件 {adopted}、改大小 {resized}、清空壳 {pruned}，用时 {rep['seconds']}s")
    return rep


def probe_metadata(conn, ffprobe: str = "", limit: int = 200, log: Optional[Callable] = None) -> dict:
    """给还没元数据的文件补时长/分辨率（P2.6）。失败留空，绝不阻断入库。"""
    log = log or (lambda *a, **k: None)
    if not ffprobe:
        ffs = _core().ffmpeg_paths(_core().load_config())
        ffprobe = ffs[1] or ""
    if not ffprobe or not Path(ffprobe).exists():
        return {"probed": 0, "failed": 0, "skipped_reason": "ffprobe 不可用"}

    rows = list(conn.execute(
        "SELECT id, file_path FROM file_record WHERE file_status='OK' AND duration IS NULL "
        "ORDER BY updated_at ASC LIMIT ?", (int(limit),)))
    ok = fail = 0
    for row in rows:
        try:
            out = subprocess.run(
                [ffprobe, "-v", "error", "-print_format", "json",
                 "-show_entries", "format=duration:stream=width,height", str(row["file_path"])],
                capture_output=True, timeout=PROBE_TIMEOUT,
                # 同样要藏窗口：补元数据是一个文件一次，露出来就是一串黑框闪
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if out.returncode != 0:
                fail += 1
                continue
            data = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
            duration = float((data.get("format") or {}).get("duration") or 0) or None
            width = height = None
            for st in data.get("streams") or []:
                if st.get("width") and st.get("height"):
                    width, height = int(st["width"]), int(st["height"])
                    break
            with conn:
                conn.execute(
                    "UPDATE file_record SET duration=?, width=?, height=?, updated_at=? WHERE id=?",
                    (duration, width, height, db.now_text(), row["id"]),
                )
            ok += 1
        except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError):
            fail += 1
    log(f"[媒体库] 元数据 {ok} 条成功，{fail} 条失败（失败不影响索引）")
    return {"probed": ok, "failed": fail}


# ---------------------------------------------------------------- 查询（界面用）

SORT_KEYS = ("title", "season", "files", "have_upto", "duration", "res", "status", "path")


def extensions(conn) -> list[str]:
    """索引库里出现过的扩展名（小写、不带点、去重），给界面的格式筛选下拉用。

    库里存的是 `path.suffix.lower()`，带点；对外统一成 `mp4` 这种更符合下拉框的样子。
    """
    return [str(r[0]).lstrip(".").lower() for r in conn.execute(
        "SELECT DISTINCT extension FROM file_record WHERE extension IS NOT NULL AND extension<>'' "
        "ORDER BY extension")]


def list_assets(conn, query: str = "", ext: str = "", status: str = "", limit: int = 0,
                sort: str = "title", desc: bool = False) -> list[dict]:
    """资产列表 + 关联文件数量。query 匹配标题，ext 过滤扩展名，status 过滤 file_status。

    sort / desc 只管显示顺序，不改任何数据；未知 sort 键回落成标题升序。
    """
    sql = """
        SELECT a.id, a.title, a.season, a.kind, a.have_upto, a.enabled, a.status,
               COUNT(f.id) AS files,
               GROUP_CONCAT(f.file_path, '|') AS all_paths,
               SUM(CASE WHEN f.file_status='MISSING' THEN 1 ELSE 0 END) AS missing,
               SUM(CASE WHEN f.file_status='OK' THEN 1 ELSE 0 END) AS ok_files,
               MAX(f.duration) AS duration,
               MAX(f.width) AS width, MAX(f.height) AS height
        FROM asset a LEFT JOIN file_record f ON f.asset_id = a.id
        GROUP BY a.id
    """
    rows = [dict(r) for r in conn.execute(sql)]
    for r in rows:
        r["sample_path"] = _display_path(r.pop("all_paths") or "")
    q = query.strip().lower()
    if q:
        rows = [r for r in rows if q in (r["title"] or "").lower()]
    if ext:
        # 库里 extension 带点（.mp4），调用方可能给 mp4 也可能给 .mp4，
        # 两种写法都认；大小写也不敏感
        want = ext.lower().lstrip(".")
        keep = {r[0] for r in conn.execute(
            "SELECT DISTINCT asset_id FROM file_record "
            "WHERE LOWER(extension) IN (?, ?)", (want, "." + want))}
        rows = [r for r in rows if r["id"] in keep or (r["files"] == 0)]
    if status == "missing":
        rows = [r for r in rows if (r["missing"] or 0) > 0]
    elif status == "present":
        # 「全部」= 磁盘上真有成片的条目。零文件（只有追更清单条目）和"文件全丢"的
        # 都不进这一档：媒体库要对着磁盘说话，追更清单另有一页。
        rows = [r for r in rows if (r["ok_files"] or 0) > 0]

    def _key(r: dict) -> tuple:
        title = (r.get("title") or "").lower()
        if sort == "res":
            return ((r.get("width") or 0) * (r.get("height") or 0), title)
        if sort == "duration":
            return (float(r.get("duration") or 0), title)
        if sort == "status":
            return ((r.get("missing") or 0) > 0, title)
        if sort == "path":
            return ((r.get("sample_path") or "").lower(), title)
        if sort in ("files", "have_upto", "season"):
            return (r.get(sort) or 0, title)
        return (title, r.get("season") or 1)

    rows.sort(key=_key, reverse=bool(desc))
    return rows[:limit] if limit else rows


def _display_path(paths: str) -> str:
    """同一条资产挂了多个文件时，列表里优先展示"带集数、集数最大"的那一个。

    否则像 `精华/<剧名>.mp4` 这种散片会因为排序靠前，把真正的 1-N 成片顶掉。
    """
    items = [p for p in paths.split("|") if p]
    if not items:
        return ""
    best, best_end = "", -1
    for p in items:
        try:
            parsed = _parse(Path(p))
        except Exception:
            parsed = None
        if parsed and int(parsed["end"]) > best_end:
            best, best_end = p, int(parsed["end"])
    return best or items[0]


def files_of(conn, asset_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM file_record WHERE asset_id=? ORDER BY file_path", (asset_id,))]


def missing_files(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM file_record WHERE file_status='MISSING' ORDER BY file_path")]


def relocate_file(conn, old_path, new_path) -> dict:
    """把索引里的一条文件记录指到新位置（缺失行的就地修复）。

    只改 `file_record`：路径、path_key、大小、状态回 OK。不动磁盘上的文件。
    新路径如果已经被另一条记录占着（同一文件被扫过两次），就把旧的缺失记录删掉，
    免得两条记录抢同一个 path_key（`path_key` 上有唯一约束）。
    """
    new_path = Path(new_path)
    if not new_path.exists():
        return {"ok": False, "detail": f"新位置不存在：{new_path}"}
    new_key = db.norm_key(new_path)
    ts = db.now_text()
    size = None
    with contextlib.suppress(OSError):
        size = new_path.stat().st_size
    old_key = db.norm_key(Path(old_path)) if old_path else ""
    row = conn.execute(
        "SELECT id FROM file_record WHERE path_key=?", (old_key,)).fetchone() if old_key else None
    clash = conn.execute(
        "SELECT id FROM file_record WHERE path_key=?", (new_key,)).fetchone()
    try:
        with conn:
            if row is not None:
                fid = str(row["id"])
                if clash is not None and str(clash["id"]) != fid:
                    # 新路径已有记录：删旧的那条（它指的是已经不存在的文件）
                    conn.execute("DELETE FROM file_record WHERE id=?", (fid,))
                    conn.execute(
                        "UPDATE file_record SET file_status='OK', updated_at=? WHERE id=?",
                        (ts, str(clash["id"])))
                    return {"ok": True, "detail": "新位置已有记录，已合并到那一条"}
                conn.execute(
                    "UPDATE file_record SET file_path=?, path_key=?, filename=?, extension=?, "
                    "size_bytes=?, file_status='OK', updated_at=? WHERE id=?",
                    (str(new_path), new_key, new_path.name, new_path.suffix.lower(),
                     size, ts, fid))
                return {"ok": True, "detail": f"已指向 {new_path.name}"}
            # 旧路径在索引里没有（用户删过/换过库）：直接补一条记录，挂到同资产的后面
            ref = conn.execute(
                "SELECT asset_id FROM file_record WHERE file_path LIKE ? LIMIT 1",
                (f"%{new_path.name}",)).fetchone()
            asset = ref["asset_id"] if ref else None
            db.upsert_file(conn, {
                "id": "f-" + hashlib.sha1(new_key.encode("utf-8")).hexdigest()[:16],
                "asset_id": asset,
                "file_path": str(new_path),
                "path_key": new_key,
                "size_bytes": size,
                "file_status": "OK",
                "last_verified_at": ts,
                "created_at": ts,
            })
        return {"ok": True, "detail": f"索引里原来没有这一条，已补上 {new_path.name}"}
    except sqlite3.IntegrityError as exc:
        return {"ok": False, "detail": f"路径冲突：{exc}"}


def repair_filenames(conn) -> int:
    """把 `filename` / `extension` 校正成 `file_path` 的尾名，返回修正行数。

    历史版本的 `relocate_file()` 改了 `file_path`/`path_key` 却漏改 `filename`，
    界面上就会露出旧文件名（改名前/后名字对不上）。只动这两列，不动磁盘。
    """
    ts = db.now_text()
    fixed = 0
    with conn:
        for r in conn.execute(
                "SELECT id, file_path, filename, extension FROM file_record").fetchall():
            path = Path(r["file_path"] or "")
            if not str(path):
                continue
            want_name, want_ext = path.name, path.suffix.lower()
            if r["filename"] != want_name or (r["extension"] or "") != want_ext:
                conn.execute(
                    "UPDATE file_record SET filename=?, extension=?, updated_at=? WHERE id=?",
                    (want_name, want_ext, ts, str(r["id"])))
                fixed += 1
    return fixed


def duplicate_groups(conn, min_count: int = 2) -> list[dict]:
    """疑似重复：同名文件出现在多处（只用文件名+大小判定，不当成结论）。"""
    rows = [dict(r) for r in conn.execute(
        "SELECT filename, size_bytes, COUNT(*) AS n, GROUP_CONCAT(file_path, '|') AS paths "
        "FROM file_record GROUP BY filename, size_bytes HAVING n >= ? ORDER BY n DESC",
        (int(min_count),))]
    return rows


def link_file_to_asset(conn, path_key: str, asset_id: Optional[str]) -> int:
    ts = db.now_text()
    with conn:
        cur = conn.execute(
            "UPDATE file_record SET asset_id=?, updated_at=? WHERE path_key=?",
            (asset_id, ts, path_key))
    return cur.rowcount


def record_verify(conn, path, result: dict, asset_id: Optional[str] = None) -> str:
    """把一次校验结果写进 `file_record`（P5 / T5.1）。返回文件记录 id。

    失败也照样写：`file_status` 记成 `BAD`，`last_verified_at` 更新，
    这样界面能看出"这个文件被查过、确实有问题"，而不是显示成没查过。
    已有的资产关联不覆盖（`asset_id=None` 时沿用旧值）。
    """
    path = Path(path)
    key = db.norm_key(path)
    ts = db.now_text()
    row = conn.execute(
        "SELECT id, asset_id, created_at FROM file_record WHERE path_key=?", (key,)).fetchone()
    if row:
        file_id = str(row["id"])
        asset = row["asset_id"] if asset_id is None else asset_id
        created = row["created_at"] or ts
    else:
        file_id = "f-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        # 不替它编资产 id：file_record.asset_id 有外键，编一个不存在的资产会直接报错。
        # 让媒体库下次扫描时把这条文件挂到对应资产上（link_file_to_asset 会补）。
        asset = asset_id
        created = ts
    checksum = result.get("sha256")
    db.upsert_file(conn, {
        "id": file_id,
        "asset_id": asset,
        "file_path": str(path),
        "path_key": key,
        "size_bytes": int(result.get("size") or 0) or None,
        "checksum_algorithm": "sha256" if checksum else None,
        "checksum": checksum,
        "duration": result.get("duration"),
        "file_status": "OK" if result.get("ok") else "BAD",
        "last_verified_at": ts,
        "created_at": created,
    })
    return file_id
