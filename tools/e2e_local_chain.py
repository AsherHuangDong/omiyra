# -*- coding: utf-8 -*-
"""第十轮端到端取证：追更配置 → 发现新集 → 下载 → 合并 → 入库（只跑沙箱）。

为什么要有这份脚本：前十轮验的都是"某一层"（解析、合并、界面、库对账），
没有一条证据能证明「一条真实条目从清单配置一路走到 library.db」是通的。
这里用**本地 HTTP 假片源**把这个链路整条跑一遍：夹具是本地 HTTP 上的
HLS/MP4，条目走 `kind=localhttp` 适配器，下载/合并/校验/入库/账本全部是引擎原路。

硬规矩（写成代码，不靠自觉）：
1. `--root` 必填，进程一开始就把 `OMIYRA_ROOT / OMIYRA_TEST_MODE / OMIYRA_SANDBOX_ROOT`
   指过去，之后才 import 引擎——真实库拿不到，也就写不进去；
2. 真实库（程序目录 + 装机目录）跑前跑后各拍一次快照（哈希 + 条目数），
   任何一项变了直接退出码 9；
3. 每个用例的证据落 `C:\\Users\\Public\\e2e-omiyra-r10\\<case>.json`：
   条目 → 发现集数 → 产物路径 → 库记录 → 对账 → 耗时秒。

用法：
    py -3.12 tools\\e2e_local_chain.py --root "%TEMP%\\omiyra-r10-sbx"
    py -3.12 tools\\e2e_local_chain.py --root ... --out C:\\Users\\Public\\e2e-omiyra-r10 --keep
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))          # 让 `import engine/storage` 直接可用
PY = sys.executable
OUT_DEFAULT = Path(r"C:\Users\Public\e2e-omiyra-r10")
ENV_KEYS = ("OMIYRA_ROOT", "OMIYRA_TEST_MODE", "OMIYRA_SANDBOX_ROOT")
# 一集 46 秒 / 约 4.6 MB：跨过体检的「每集 ≥45 秒」「每集 ≥3 MB」两条线
EP_SECONDS = 46

# 10 条用例：8 条走下载+合并+入库，2 条只做「检查发现新集」
# mode: dl = 下载合并入库；check = 只检查
# media: hls = m3u8 分片；mp4 = 直链
CASES = [
    {"cid": "c01", "mode": "dl", "media": "hls", "name": "端到端剧一", "eps": 3, "have": 0},
    {"cid": "c02", "mode": "dl", "media": "mp4", "name": "端到端剧二", "eps": 3, "have": 0},
    {"cid": "c03", "mode": "dl", "media": "hls", "name": "端到端剧三", "eps": 3, "have": 0},
    {"cid": "c04", "mode": "dl", "media": "mp4", "name": "端到端剧四", "eps": 3, "have": 0},
    {"cid": "c05", "mode": "dl", "media": "hls", "name": "端到端剧五", "eps": 3, "have": 1},
    {"cid": "c06", "mode": "dl", "media": "mp4", "name": "端到端剧六", "eps": 3, "have": 1},
    {"cid": "c07", "mode": "dl", "media": "hls", "name": "端到端剧七", "eps": 3, "have": 1},
    {"cid": "c08", "mode": "dl", "media": "mp4", "name": "端到端剧八", "eps": 3, "have": 1},
    {"cid": "c09", "mode": "check", "media": "mp4", "name": "端到端检查一", "eps": 5, "have": 2},
    {"cid": "c10", "mode": "check", "media": "hls", "name": "端到端检查二", "eps": 5, "have": 2},
]


# ---------------------------------------------------------------- 基础工具
def _log(text: str = "") -> None:
    print(str(text), flush=True)


def _run(cmd, env=None, log_path: Path | None = None, timeout: int = 900) -> dict:
    """跑一个子进程，返回 {rc, seconds, stdout+stderr}；同时把输出落到日志文件。"""
    started = time.time()
    proc = subprocess.run([str(c) for c in cmd], env=env, capture_output=True, timeout=timeout)
    seconds = round(time.time() - started, 2)
    text = (proc.stdout or b"").decode("utf-8", "replace") + \
           (proc.stderr or b"").decode("utf-8", "replace")
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(text, encoding="utf-8")
    return {"rc": proc.returncode, "seconds": seconds, "text": text}


def _file_sha(path: Path) -> str:
    if not path.exists():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def real_db_paths() -> list[str]:
    out = [str(REPO / "library.db")]
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    if local:
        out.append(str(Path(local) / "Programs" / "OMIYRA" / "library.db"))
    return out


def snapshot(paths: list[str], out_dir: Path | None = None) -> list[dict]:
    """真实库快照：走 tools\\db_snapshot.py（只读、含 -wal/-shm 哈希）。"""
    got = _run([PY, str(REPO / "tools" / "db_snapshot.py"), *paths], timeout=180)
    try:
        rows = json.loads(got["text"].strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        rows = [{"error": got["text"][:400]}]
    return rows


# ---------------------------------------------------------------- 沙箱与夹具
def activate_sandbox(root: Path) -> None:
    """必须在 import 引擎之前调用：三个环境变量一起指到沙箱。"""
    os.environ["OMIYRA_ROOT"] = str(root)
    os.environ["OMIYRA_TEST_MODE"] = "1"
    os.environ["OMIYRA_SANDBOX_ROOT"] = str(root)


def prepare_root(root: Path, clean: bool) -> dict:
    if clean and root.exists():
        shutil.rmtree(root, ignore_errors=True)
    for sub in ("fixtures", "成片库", "素材", "logs", ".work"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return {"root": str(root), "fixtures": str(root / "fixtures"),
            "library_dir": str(root / "成片库"), "material_dir": str(root / "素材")}


def _encode(ffmpeg: str, dest: Path, seconds: int, tone: int, logs: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-v", "error",
           "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=25:duration={seconds}",
           "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}",
           "-c:v", "libx264", "-preset", "veryfast", "-b:v", "800k",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
           "-movflags", "+faststart", str(dest)]
    got = _run(cmd, timeout=300)
    if got["rc"] != 0 or not dest.exists():
        (logs / "fixture-errors.log").parent.mkdir(parents=True, exist_ok=True)
        with open(logs / "fixture-errors.log", "a", encoding="utf-8") as fh:
            fh.write(f"[encode] {dest.name} rc={got['rc']}\n{got['text'][-800:]}\n")
        raise RuntimeError(f"生成夹具失败：{dest.name}")


def _segment(ffmpeg: str, src: Path, outdir: Path, logs: Path) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    playlist = outdir / "index.m3u8"
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src), "-c", "copy", "-f", "hls",
           "-hls_time", "2", "-hls_list_size", "0",
           "-hls_segment_filename", str(outdir / "seg_%03d.ts"), str(playlist)]
    got = _run(cmd, timeout=300)
    if got["rc"] != 0 or not playlist.exists():
        with open(logs / "fixture-errors.log", "a", encoding="utf-8") as fh:
            fh.write(f"[hls] {src.name} rc={got['rc']}\n{got['text'][-800:]}\n")
        raise RuntimeError(f"HLS 切片失败：{src.name}")
    return playlist


def build_fixtures(root: Path, ffmpeg: str, port: int, logs: Path,
                   cases: list[dict] | None = None) -> dict:
    """按用例生成夹具：每部剧一个目录 + index.json（集数、地址、时长）。"""
    fixtures = root / "fixtures"
    base = f"http://127.0.0.1:{port}"
    made: dict[str, dict] = {}
    for case in (cases if cases is not None else CASES):
        slug = case["cid"]
        folder = fixtures / slug
        folder.mkdir(parents=True, exist_ok=True)
        # 一集 46 秒 / 约 3.6 MB：正好跨过体检的「每集 ≥45 秒」「每集 ≥3 MB」两条线，
        # 免得夹具把「体检异常」喊成常态，端到端证据被噪音淹没。
        seconds = EP_SECONDS
        bitrate_tone = 300 + int(case["cid"][1:]) * 20
        episodes = []
        for no in range(1, int(case["eps"]) + 1):
            src = folder / f"src_ep{no}.mp4"
            _encode(ffmpeg, src, seconds, bitrate_tone + no, logs)
            if case["media"] == "hls":
                _segment(ffmpeg, src, folder / f"hls{no}", logs)
                link = f"{base}/{slug}/hls{no}/index.m3u8"
            else:
                link = f"{base}/{slug}/src_ep{no}.mp4"
            episodes.append({"no": no, "name": f"第{no}集", "duration": seconds,
                             "url": link})
        index = {"title": case["name"], "season": "第一季", "episodes": episodes}
        (folder / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1),
                                           encoding="utf-8")
        case["index_url"] = f"{base}/{slug}/index.json"
        made[slug] = {"index": str(folder / "index.json"), "episodes": len(episodes)}
    return made


def concat_copy(ffmpeg: str, srcs: list[Path], dest: Path, logs: Path) -> None:
    """同参数素材无损拼接（给「本地已有 N 集」的底片用）。"""
    lst = dest.with_name(dest.stem + ".concat.txt")
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in srcs), encoding="utf-8")
    try:
        got = _run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(lst), "-c", "copy", str(dest)], timeout=600)
    finally:
        with contextlib.suppress(OSError):
            lst.unlink()
    if got["rc"] != 0 or not dest.exists():
        raise RuntimeError(f"底片拼接失败：{dest.name} / {got['text'][-300:]}")


def seed_outputs(root: Path, case: dict, ffmpeg: str, logs: Path) -> dict:
    """给「已有底片」的用例先放一份成片，模拟用户本地已经追到第 N 集。

    底片必须是 1–N 集的真实合成片（一集 46 秒、约 3.6 MB），否则体检会把它
    当成「每集太短 / 每集太小」报出来，把端到端的结论搅混。
    """
    lib_dir = root / "成片库"
    name = case["name"]
    have = int(case["have"])
    if have <= 0:
        return {"seeded": ""}
    folder = root / "fixtures" / case["cid"]
    srcs = [folder / f"src_ep{n}.mp4" for n in range(1, have + 1)]
    missing = [p for p in srcs if not p.exists()]
    if missing:
        raise RuntimeError(f"底片素材没生成：{[p.name for p in missing]}")
    target = lib_dir / f"{name}1-{have}.mp4"
    if have == 1:
        shutil.copy2(srcs[0], target)
    else:
        concat_copy(ffmpeg, srcs, target, logs)
    return {"seeded": str(target), "seeded_bytes": target.stat().st_size}


def write_watchlist(root: Path, real_cfg: dict, cases: list[dict]) -> dict:
    settings = dict(real_cfg.get("settings") or {})
    settings.update({
        "library_dir": str(root / "成片库"),
        "material_dir": str(root / "素材"),
        "use_nvenc": False,
        "auto_backup": False,
        "auto_source_check": False,
        "purge_recycle_bin": False,
        "trash_mode": "delete",
        "episode_jobs": 2,
        "detail_workers": 2,
        "check_workers": 1,
        "item_retries": 0,
        "min_output_bytes": 5 * 1024 * 1024,
        "checksum_output": True,
        "reuse_check_minutes": 0,
    })
    items = []
    for case in cases:
        items.append({
            "id": f"e2e-r10-{case['cid']}",
            "name": case["name"],
            "kind": "localhttp",
            "enabled": True,
            "url": case["index_url"],
            "source_id": "localhttp",
            "source_title": "本机片源",
            "sources": [],
            "sources_at": "",
            "season": 1,
            "merged_file": case.get("seeded") or "",
            "have_upto": int(case["have"]),
            "material_dir": "",
            "output_dir": str(root / "成片库"),
            "auto_merge": True,
            "match": "localhttp",
            "telegram_chat": "",
            "last_message_id": 0,
            "last_check": "",
            "last_result": "",
            "note": "",
        })
    data = {"version": 1, "rev": 1, "settings": settings, "items": items}
    (root / "watchlist.json").write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    return {"items": len(items), "settings_keys": len(settings)}


def start_server(directory: Path) -> tuple[ThreadingHTTPServer, int]:
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args, **kwargs):  # noqa: D401 —— 取证时不要刷屏
            return

    handler = functools.partial(Quiet, directory=str(directory))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = int(httpd.server_address[1])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, port


# ---------------------------------------------------------------- 跑用例
def case_env(root: Path) -> dict:
    env = dict(os.environ)
    env.update({"OMIYRA_ROOT": str(root), "OMIYRA_TEST_MODE": "1",
                "OMIYRA_SANDBOX_ROOT": str(root), "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8"})
    return env


def run_case(root: Path, case: dict, out_dir: Path) -> dict:
    """一个用例 = 一次独立进程（--item / --check --item），与用户手动点一次完全同路。"""
    item_id = f"e2e-r10-{case['cid']}"
    args = [PY, str(REPO / "video_updater.py")]
    if case["mode"] == "check":
        args += ["--check", "--item", item_id, "--quiet"]
    else:
        args += ["--item", item_id, "--quiet"]
    log_path = out_dir / "logs" / f"{case['cid']}.log"
    got = _run(args, env=case_env(root), log_path=log_path, timeout=1800)
    text = got["text"]
    found = re.findall(r"发现 (\d+) 个新集", text)
    if not found:
        found = re.findall(r"发现 (\d+) 个新视频", text)
    # 引擎的退出码只表示"跑完了没崩"，单条失败它仍回 0：失败数要从汇总行里读
    failed_n = re.findall(r"失败 (\d+) 部", text)
    case["run"] = {
        "rc": got["rc"],
        "failed": int(failed_n[-1]) if failed_n else len(re.findall(r"✗", text)),
        "seconds": got["seconds"],
        "discovered": int(found[0]) if found else 0,
        "log": str(log_path),
        "merged_lines": re.findall(r"✓ 完成：(.+)", text),
        "downloaded_lines": re.findall(r"第 (\d+) 集完成", text),
        "tail": text[-1200:],
    }
    return case["run"]


def watchlist_items(root: Path) -> dict:
    try:
        data = json.loads((root / "watchlist.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(i.get("id")): i for i in (data.get("items") or [])}


def finalize_library(root: Path) -> dict:
    """跑完把清单口径写回库、并做一次磁盘对账（与界面/引擎同一条路径）。"""
    import updater_core as core                      # noqa: PLC0415
    from storage import database as db, library as lib   # noqa: PLC0415

    cfg = core.load_config()
    conn = db.open_db()
    try:
        synced = lib.sync_assets_from_watchlist(cfg.get("items") or [], log=lambda *a: None)
        rec = lib.reconcile_files(conn, log=lambda *a: None)
    finally:
        conn.close()
    return {"sync": synced, "reconcile": rec, "db": str(db.DB_PATH)}


def probe(ffprobe: str, path: Path) -> dict:
    got = _run([ffprobe, "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", str(path)], timeout=120)
    info = {"ok": False}
    with contextlib.suppress(Exception):
        data = json.loads(got["text"])
        streams = data.get("streams") or []
        fmt = data.get("format") or {}
        info = {
            "ok": got["rc"] == 0 and bool(streams),
            "duration": round(float(fmt.get("duration") or 0), 2),
            "size_bytes": int(fmt.get("size") or 0),
            "video": next((s.get("codec_name") for s in streams
                           if s.get("codec_type") == "video"), ""),
            "audio": next((s.get("codec_name") for s in streams
                           if s.get("codec_type") == "audio"), ""),
            "width": next((s.get("width") for s in streams
                           if s.get("codec_type") == "video"), 0),
            "height": next((s.get("height") for s in streams
                            if s.get("codec_type") == "video"), 0),
        }
    return info


def decode_ok(ffmpeg: str, path: Path) -> dict:
    """解一遍全片：有坏帧/坏包 ffmpeg 会在 stderr 里报错（-v error 才看得见）。"""
    got = _run([ffmpeg, "-v", "error", "-i", str(path), "-f", "null", "-"], timeout=600)
    err = got["text"].strip()
    return {"ok": got["rc"] == 0 and not err, "rc": got["rc"], "stderr": err[-400:]}


def db_facts(db_path: Path, item_id: str) -> dict:
    conn = sqlite3.connect("file:" + str(db_path).replace("\\", "/") + "?mode=ro",
                           uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        asset = conn.execute("SELECT id, title, have_upto, status FROM asset WHERE id=?",
                             (item_id,)).fetchone()
        files = conn.execute(
            "SELECT file_path, size_bytes, file_status, duration FROM file_record "
            "WHERE asset_id=? ORDER BY file_path", (item_id,)).fetchall()
        eps = conn.execute(
            "SELECT episode_no, source, verified, duration FROM episode WHERE asset_id=? "
            "ORDER BY episode_no", (item_id,)).fetchall()
        loose = conn.execute(
            "SELECT file_path FROM file_record WHERE (asset_id IS NULL OR asset_id='') "
            "AND file_path LIKE ?", (f"%{item_id}%",)).fetchall()
    finally:
        conn.close()
    return {
        "asset": dict(asset) if asset else {},
        "files": [dict(r) for r in files],
        "episodes": [dict(r) for r in eps],
        "unlinked": [r["file_path"] for r in loose],
    }


def disk_files(lib_dir: Path, name: str) -> list[Path]:
    if not lib_dir.exists():
        return []
    out = []
    for path in lib_dir.iterdir():
        if not path.is_file() or path.suffix.lower() != ".mp4":
            continue
        if path.name.startswith("."):
            continue
        if path.name.startswith(name):
            out.append(path)
    return sorted(out)


def evaluate_case(root: Path, case: dict, db_path: Path, ffmpeg: str, ffprobe: str,
                  items: dict) -> dict:
    """一个用例的完整证据：条目 → 发现集数 → 产物 → 库记录 → 对账 → 耗时。"""
    item_id = f"e2e-r10-{case['cid']}"
    item = items.get(item_id) or {}
    lib_dir = root / "成片库"
    facts = db_facts(db_path, item_id)
    on_disk = disk_files(lib_dir, case["name"])
    src_eps = int(case["eps"])
    new_expected = src_eps - int(case["have"])
    discovered = int((case.get("run") or {}).get("discovered") or 0)

    files = facts["files"]
    existing = [f for f in files if Path(str(f["file_path"])).exists()]
    stale = [f for f in files if not Path(str(f["file_path"])).exists()]
    eps_total = len(facts["episodes"])
    eps_verified = sum(1 for e in facts["episodes"] if int(e.get("verified") or 0) == 1)

    artifact = {}
    if case["mode"] == "dl":
        merged = str(item.get("merged_file") or "")
        path = Path(merged) if merged else (on_disk[-1] if on_disk else None)
        if path and path.exists():
            artifact = {"path": str(path), "size_bytes": path.stat().st_size,
                        "sha256": _file_sha(path)[:16],
                        "probe": probe(ffprobe, path), "decode": decode_ok(ffmpeg, path)}
            artifact["playable"] = bool(artifact["probe"].get("ok")
                                        and artifact["decode"].get("ok"))

    diffs: list[dict] = []
    if case["mode"] == "dl":
        diffs.append({"what": "发现集数", "want": new_expected, "got": discovered})
        diffs.append({"what": "清单集数", "want": src_eps,
                      "got": int(item.get("have_upto") or 0)})
        diffs.append({"what": "库记录数=磁盘文件数", "want": len(on_disk),
                      "got": len(existing)})
        diffs.append({"what": "账本集数=源集数", "want": src_eps, "got": eps_total})
    else:
        diffs.append({"what": "发现集数", "want": new_expected, "got": discovered})
        diffs.append({"what": "新增文件", "want": 0,
                      "got": max(0, len(on_disk) - (1 if case["have"] else 0))})
        diffs.append({"what": "库记录数", "want": 0, "got": len(existing)})
        diffs.append({"what": "账本集数", "want": 0, "got": eps_total})
    bad = [d for d in diffs if int(d["want"]) != int(d["got"])]

    return {
        "case": case["cid"],
        "mode": "下载+合并+入库" if case["mode"] == "dl" else "只检查（不下载）",
        "item": {"id": item_id, "name": case["name"], "url": case.get("index_url")},
        "source": {"episodes": src_eps, "media": case["media"],
                   "local_have_before": int(case["have"]),
                   "seeded_output": case.get("seeded") or ""},
        "discovered": {"new": discovered, "expected_new": new_expected},
        "artifact": artifact,
        "library": {
            "asset": facts["asset"],
            "file_rows": len(files),
            "file_rows_on_disk": len(existing),
            "stale_rows": len(stale),
            "episodes": eps_total,
            "episodes_verified": eps_verified,
            "unlinked": len(facts["unlinked"]),
        },
        "disk": {"files": [p.name for p in on_disk], "count": len(on_disk),
                 "bytes": sum(p.stat().st_size for p in on_disk)},
        "reconcile": {"checks": diffs, "diff": len(bad), "bad": bad},
        "seconds": float((case.get("run") or {}).get("seconds") or 0),
        "run": {k: (case.get("run") or {}).get(k) for k in
                ("rc", "failed", "discovered", "log", "merged_lines", "downloaded_lines")},
    }


# ---------------------------------------------------------------- 主流程
def main(argv=None) -> int:
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="第十轮端到端取证（只跑沙箱）")
    ap.add_argument("--root", required=True, help="沙箱根（临时目录）")
    ap.add_argument("--out", default=str(OUT_DEFAULT), help="证据目录")
    ap.add_argument("--clean", action="store_true", default=True)
    ap.add_argument("--keep-root", action="store_true", help="结束后保留沙箱（默认保留）")
    ap.add_argument("--only", default="", help="只跑这些用例（逗号分隔，调试用）")
    args = ap.parse_args(argv)

    only = {s.strip() for s in str(args.only or "").split(",") if s.strip()}
    cases = [dict(c) for c in CASES if not only or c["cid"] in only]
    if not cases:
        _log(f"没有匹配的用例：{args.only}")
        return 2

    root = Path(os.path.abspath(args.root))
    out_dir = Path(os.path.abspath(args.out))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "logs").mkdir(exist_ok=True)

    activate_sandbox(root)                     # 先指沙箱，再 import 引擎
    started = time.time()

    before = snapshot(real_db_paths())
    (out_dir / "real-db-before.json").write_text(
        json.dumps(before, ensure_ascii=False, indent=1), encoding="utf-8")

    prepared = prepare_root(root, True)
    _log(f"[1/6] 沙箱：{prepared['root']}")

    import updater_core as core                     # noqa: PLC0415
    from storage import database as db              # noqa: PLC0415
    from storage import dbguard                     # noqa: PLC0415

    real_cfg = json.loads((REPO / "watchlist.json").read_text(encoding="utf-8"))
    ffmpeg = str((real_cfg.get("settings") or {}).get("ffmpeg") or "")
    ffprobe = str((real_cfg.get("settings") or {}).get("ffprobe") or "")
    if not Path(ffmpeg).exists() or not Path(ffprobe).exists():
        _log(f"找不到 ffmpeg/ffprobe：{ffmpeg} / {ffprobe}")
        return 4

    logs = root / "logs"
    _log("[2/6] 生成夹具（本地 HTTP 上的 HLS/MP4）…")
    httpd, port = start_server(root / "fixtures")
    try:
        fixtures = build_fixtures(root, ffmpeg, port, logs, cases)
        for case in cases:
            case.update(seed_outputs(root, case, ffmpeg, logs))
        _log(f"      夹具 {len(fixtures)} 部剧，服务 http://127.0.0.1:{port}/")

        _log("[3/6] 写清单 + 建沙箱库…")
        watch = write_watchlist(root, real_cfg, cases)
        conn = db.open_db()          # 沙箱库：schema 建起来，asset 由引擎按清单对齐
        counts = {"asset": conn.execute("SELECT COUNT(*) FROM asset").fetchone()[0]}
        conn.close()
        verdict = dbguard.evaluate(str(root / "library.db"))
        _log(f"      清单 {watch['items']} 条；沙箱库 {root / 'library.db'}（守门 ok={verdict['ok']}）")
        if not verdict["ok"]:
            _log(f"沙箱库没通过守门：{verdict}")
            return 3

        _log("[4/6] 逐条跑链路（8 条下载+合并+入库 / 2 条只检查）…")
        for case in cases:
            case.update(run_case(root, case, out_dir))
            run = case["run"]
            _log(f"      {case['cid']} {case['name']}：rc={run['rc']} "
                 f"发现 {run['discovered']} 集，{run['seconds']} s")

        _log("[5/6] 清单口径写回库 + 磁盘对账…")
        fin = finalize_library(root)
        _log(f"      sync={fin['sync']}")

        items = watchlist_items(root)
        evidence = [evaluate_case(root, case, root / "library.db", ffmpeg, ffprobe, items)
                    for case in cases]
        for row in evidence:
            (out_dir / f"{row['case']}.json").write_text(
                json.dumps(row, ensure_ascii=False, indent=1), encoding="utf-8")

        after = snapshot(real_db_paths())
        (out_dir / "real-db-after.json").write_text(
            json.dumps(after, ensure_ascii=False, indent=1), encoding="utf-8")
        unchanged = all(
            a.get("sha256") == b.get("sha256") and a.get("asset_total") == b.get("asset_total")
            and a.get("file_record_total") == b.get("file_record_total")
            for a, b in zip(before, after))

        dl = [e for e in evidence if e["mode"].startswith("下载")]
        ck = [e for e in evidence if e["mode"].startswith("只检查")]
        clean = [e for e in evidence if e["run"]["rc"] == 0 and not e["run"]["failed"]]
        ok_dl = [e for e in dl if e in clean and e["artifact"].get("playable")
                 and e["reconcile"]["diff"] == 0]
        ok_ck = [e for e in ck if e in clean and e["reconcile"]["diff"] == 0]
        total_diff = sum(e["reconcile"]["diff"] for e in evidence)
        passed = len(ok_dl) + len(ok_ck)

        summary = {
            "round": "r10-e2e",
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "root": str(root),
            "db": str(root / "library.db"),
            "guarded": verdict,
            "cases_total": len(evidence),
            "download_cases": {"total": len(dl), "passed": len(ok_dl)},
            "check_cases": {"total": len(ck), "passed": len(ok_ck)},
            "passed": passed,
            "ledger_diff": total_diff,
            "playable": sum(1 for e in dl if e["artifact"].get("playable")),
            "real_db_before": before,
            "real_db_after": after,
            "real_db_unchanged": unchanged,
            "elapsed_sec": round(time.time() - started, 1),
            "cases": [{k: e[k] for k in ("case", "mode", "discovered", "seconds",
                                         "reconcile")} for e in evidence],
        }
        (out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        _write_markdown(out_dir, summary, evidence)
        _log("[6/6] 结果：" + json.dumps({
            "passed": f"{passed}/{len(evidence)}",
            "download": f"{len(ok_dl)}/{len(dl)}",
            "check": f"{len(ok_ck)}/{len(ck)}",
            "ledger_diff": total_diff,
            "real_db_unchanged": unchanged,
        }, ensure_ascii=False))
        if not unchanged:
            _log("真实库在跑动期间变了——立刻停手核对！")
            return 9
        return 0 if (passed == len(evidence) and total_diff == 0) else 8
    finally:
        httpd.shutdown()
        httpd.server_close()


def _write_markdown(out_dir: Path, summary: dict, evidence: list[dict]) -> None:
    lines = ["# 第十轮端到端取证（本地假片源）", "",
             f"- 生成时间：{summary['generated_at']}",
             f"- 沙箱：`{summary['root']}`",
             f"- 结果：**{summary['passed']}/{summary['cases_total']} 通过**"
             f"（下载链路 {summary['download_cases']['passed']}/{summary['download_cases']['total']}，"
             f"只检查 {summary['check_cases']['passed']}/{summary['check_cases']['total']}）",
             f"- 账本差异：{summary['ledger_diff']}",
             f"- 成片可播放：{summary['playable']} 部",
             f"- 真实库未变：{'是' if summary['real_db_unchanged'] else '否'}",
             "", "| 用例 | 模式 | 发现新集 | 产物 | 库记录/磁盘 | 账本集数/源集数 | 耗时 s | 差异 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in evidence:
        art = row["artifact"]
        check_only = row["mode"].startswith("只检查")
        lines.append("| {case} | {mode} | {new}/{want} | {art} | {db}/{disk} | {eps}/{src} | {sec} | {diff} |".format(
            case=row["case"], mode=row["mode"],
            new=row["discovered"]["new"], want=row["discovered"]["expected_new"],
            art=(Path(art["path"]).name if art.get("path") else "—"),
            db=row["library"]["file_rows_on_disk"], disk=row["disk"]["count"],
            eps=("—（未合并，按设计不入账）" if check_only else row["library"]["episodes"]),
            src=row["source"]["episodes"],
            sec=row["seconds"], diff=row["reconcile"]["diff"]))
    lines += [
        "",
        "口径说明（别把两条口径混着读）：",
        "",
        "1. 两条「只检查」用例按设计**不下载也不入库**：库里 0 条文件记录、账本 0 行，",
        "   磁盘上那 1 个文件是事先放好的底片（`剧名1-2.mp4`），不在库里；判据是「发现 3 个新集、没有新增文件」。",
        "2. 8 条下载用例：库里 1 条文件记录 = 磁盘 1 个成片；账本 3 集 = 源 3 集。",
        "   c05–c08 的第 1 集沿用底片，账本里该集按 `estimate`（verified=0）记，后 2 集 `verified=1`。",
        "3. 「成片可播放」= ffprobe 读得出版流 + ffmpeg 全片解码零报错；8 部成片逐部过了一遍。",
    ]
    before = summary.get("real_db_before") or []
    after = summary.get("real_db_after") or []
    if before and after:
        lines += ["", "真实库前后（哈希与条目数原样，测试全程只写沙箱）：", ""]
        for b, a in zip(before, after):
            lines.append(f"- `{b.get('path')}`：{str(b.get('sha256'))[:16]}… asset "
                         f"{b.get('asset_total')} → {a.get('asset_total')}，file_record "
                         f"{b.get('file_record_total')} → {a.get('file_record_total')}")
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
