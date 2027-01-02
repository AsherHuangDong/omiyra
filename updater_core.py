# -*- coding: utf-8 -*-
"""己间 OMIYRA · 核心引擎

把三个本地工具串成一条每天可自动执行的追更链路：

1. 聚合影库（D:\\tools\\youzi-dl）：检查短剧站点上有没有新集，下载缺的集；
2. Telegram 下载器 / tdl（C:\\tdl\\tdl.exe）：检查指定频道的新视频，下载到固定素材目录；
3. VideoMerger（D:\\tools\\VideoMerger）：把「已有成片 + 新集」增量合并，
   仍以「剧名1-N.mp4」写回原来的目录，位置和命名体系保持不变。

设计约束（与三个工具现有的硬规则保持一致）：
- 素材固定落在同一个素材目录，成片固定写回原目录，不新建剧集文件夹；
- 合并复用 VideoMerger 的 merge_core（探测、规格统一、时间基、concat、自检），
  不自己另写一套 FFmpeg 拼接；
- 任何一步失败都保留素材与旧成片，下次只补做没完成的部分；
- 所有写操作先写临时文件，成功后原子替换，绝不产生「(1)」副本。
"""

from __future__ import annotations

import contextlib
import copy
import concurrent.futures
import ctypes
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional
from urllib.parse import urlsplit

import brand

from shared import errors as errcodes
from shared.schema import PROGRESS_SCHEMA_VERSION


# --------------------------------------------------------------------------
# P4：任务打点（全部是"有录制器就记、没有就当无事发生"）
# --------------------------------------------------------------------------
def _task_mod():
    """懒取 engine.tasks。取不到（比如打包漏了模块）也不能让追更跑不了。"""
    try:
        from engine import tasks as mod
        return mod
    except Exception:  # noqa: BLE001
        return None


def _task_status():
    try:
        from domain import task as mod
        return mod
    except Exception:  # noqa: BLE001
        return None


def _rec_task(item: dict):
    """当前条目的 (录制器, 任务号)。没有录制器就 (None, None)。"""
    mod = _task_mod()
    rec = mod.active() if mod else None
    if rec is None:
        return None, None
    return rec, rec.task_of(item.get("id") if isinstance(item, dict) else None)


def _sched_mod():
    try:
        from engine import scheduler as mod
        return mod
    except Exception:  # noqa: BLE001
        return None


def _sleep_cancellable(seconds: float, run_task, rec) -> bool:
    """重试前的等待。中途被请求取消就提前返回 True。"""
    left = max(0.0, float(seconds or 0))
    while left > 0:
        if rec is not None and run_task and rec.cancel_requested(run_task):
            return True
        step = min(1.0, left)
        time.sleep(step)
        left -= step
    return bool(rec is not None and run_task and rec.cancel_requested(run_task))


# --------------------------------------------------------------------------
# P5：文件校验 / 命名模板 / 落位规则 / 受管清单（同样是"拿不到就退到老行为"）
# --------------------------------------------------------------------------
def _verify_mod():
    try:
        from engine import verify as mod
        return mod
    except Exception:  # noqa: BLE001
        return None


def _paths_mod():
    try:
        from engine import paths as mod
        return mod
    except Exception:  # noqa: BLE001
        return None


def _managed_mod():
    try:
        from engine import managed as mod
        return mod
    except Exception:  # noqa: BLE001
        return None


def _naming_mod():
    try:
        from engine import naming as mod
        return mod
    except Exception:  # noqa: BLE001
        return None


def _move_into_place(source, target) -> str:
    """把文件放到目标位置。跨盘走「复制 → 校验 → 删源」，同盘原子替换。

    `engine.paths` 不可用时退回原来的 `os.replace`（行为与改造前一致）。
    """
    mod = _paths_mod()
    if mod is None:
        os.replace(source, target)
        return "replace"
    return mod.safe_replace(source, target)


def _verify_output_file(path: Path, cfg: dict, log: Callable,
                        expected_duration: Optional[float] = None,
                        require_duration: bool = True,
                        min_bytes: Optional[int] = None) -> dict:
    """P5 的通用文件校验。结果拿不到时返回一个"通过"的占位，不阻断追更。"""
    mod = _verify_mod()
    if mod is None:
        return {"ok": True, "status": "OK", "size": 0, "duration": None,
                "sha256": None, "detail": "engine.verify 不可用，跳过细查"}
    settings = (cfg or {}).get("settings") or {}
    try:
        _, ffprobe = ffmpeg_paths(cfg or {"settings": {}})
    except Exception:  # noqa: BLE001
        ffprobe = ""
    want_sha = bool(settings.get("checksum_output"))
    floor = int(min_bytes if min_bytes is not None
                else (settings.get("min_output_bytes") or DEFAULT_MIN_OUTPUT_BYTES))
    if min_bytes is None:
        floor = max(floor, MIN_OUTPUT_BYTES_FLOOR)
    result = mod.verify_file(
        path, ffprobe=ffprobe,
        min_bytes=floor,
        expected_duration=expected_duration,
        want_sha=want_sha,
        require_duration=require_duration,
    )
    with contextlib.suppress(Exception):
        log(f"  校验：{mod.summarise(result)}")
    return result


def _mark_material(path: Path, item: Optional[dict] = None, origin: str = "") -> None:
    """把下载下来的素材登记成受管（P5 / T5.6）。失败不影响下载。"""
    mod = _managed_mod()
    if mod is None:
        return
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = None
    with contextlib.suppress(Exception):
        mod.mark(path, kind=mod.MATERIAL, item_id=str((item or {}).get("id") or ""),
                 origin=origin, size_bytes=size)


def _record_verify(path: Path, result: dict, item: Optional[dict] = None) -> None:
    """把校验结果写进索引库（P5 / T5.1）。库不可用只当没写，不影响落位。"""
    try:
        from storage import database as db, library as lib
        conn = db.open_db()
        try:
            lib.record_verify(conn, path, result)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        pass
    mod = _managed_mod()
    if mod is not None:
        mod.mark_output(path, item or {}, origin="merge")


def _rule_actions_for(item: dict) -> dict:
    """P5：取这条剧命中的规则动作（`naming` / `target_dir`）。取不到就空 dict。"""
    try:
        from engine import rule_engine as rules_eng
        from storage import database as db
        conn = db.open_db()
        try:
            rules = rules_eng.load_rules(conn)
        finally:
            conn.close()
        return rules_eng.first_action(rules, item) or {}
    except Exception:  # noqa: BLE001
        return {}


def _claim_item_output(item: dict) -> int:
    """把清单里记着的老成片登记成受管（首次升级时用），避免它被判成"别人的文件"。"""
    mod = _managed_mod()
    if mod is None:
        return 0
    path = item.get("merged_file")
    if not path:
        return 0
    try:
        return mod.claim_existing([path], item=item, origin="claim")
    except Exception:  # noqa: BLE001
        return 0



# --------------------------------------------------------------------------
# 固定环境（与三个工具的实际安装位置一致）
# --------------------------------------------------------------------------
# 打包成 exe 后 __file__ 指向 PyInstaller 的临时解包目录，数据写进去关掉就没了，
# 所以一律以「程序所在目录」为准：源码跑就是脚本目录，exe 跑就是 exe 所在目录。
FROZEN = bool(getattr(sys, "frozen", False))
APP_EXE = Path(sys.executable).resolve() if FROZEN else None
# v1.15.7：`OMIYRA_ROOT` 把整个数据目录指到别的目录（取证/回归的沙箱）。
# 必须在 import 之前设好——gui.py 的 `--root` 就是在 import 本模块前写进环境的。
_ROOT_OVERRIDE = str(os.environ.get("OMIYRA_ROOT", "")).strip()
TOOL_DIR = (Path(_ROOT_OVERRIDE).resolve() if _ROOT_OVERRIDE else
            (Path(sys.executable).resolve().parent if FROZEN
             else Path(__file__).resolve().parent))
# 打进 exe 的只读资源（图标等）在 _MEIPASS，源码运行时就是项目目录
RES_DIR = Path(getattr(sys, "_MEIPASS", TOOL_DIR))
CONFIG_FILE = TOOL_DIR / "watchlist.json"
STATE_FILE = TOOL_DIR / "state.json"
LOG_DIR = TOOL_DIR / "logs"
TMP_DIR = TOOL_DIR / ".work"

# v1.14.0 默认值校准：原来的「条目失败重试 = 0」等于"一次不成就记失败"，
# 遇到会话库被占用这种瞬时故障，当天不会自愈、第二天照旧失败；
# 「最小成片字节数 = 1024」则等于 1 KB 就算成片合格，坏片几乎判不出来。
DEFAULT_ITEM_RETRIES = 2
DEFAULT_MIN_OUTPUT_BYTES = 5 * 1024 * 1024
# v1.14.2：判坏片的下限抬到 1 MB。手改 json 把 min_output_bytes 调回 1024
# 等于"1 KB 也算成片"，校验会静默失效；运行时统一按这个地板兜住。
MIN_OUTPUT_BYTES_FLOOR = 1024 * 1024
# 旧默认值：只在一次性升级时用来识别"用户没动过这一项"
_OLD_DEFAULT_ITEM_RETRIES = 0
_OLD_DEFAULT_MIN_OUTPUT_BYTES = 1024


def _first_existing(candidates: list[Path], env_key: str = "") -> Path:
    """按顺序挑第一个存在的路径；一个都没有就返回第一个（后面会报缺依赖）。

    换机器时不用改代码：环境变量优先，其次「和本工具同级 / 上级的同名项目」，
    最后才是原机器上的绝对路径。
    """
    env = os.environ.get(env_key) if env_key else ""
    if env:
        given = Path(env)
        with contextlib.suppress(OSError):
            if given.exists():
                return given
    for cand in candidates:
        with contextlib.suppress(OSError):
            if cand.exists():
                return cand
    return candidates[0]


def _which(name: str) -> Path:
    found = shutil.which(name)
    return Path(found) if found else Path(name)


# 四个配套工具的安装位置：同级目录 → 常见安装盘 → 原机器路径
_NEIGHBORS = [TOOL_DIR, TOOL_DIR.parent, TOOL_DIR / "vendor", TOOL_DIR.parent / "vendor"]

JUHE_DIR = _first_existing(
    [d / "youzi-dl" for d in _NEIGHBORS] + [Path(r"D:\tools\youzi-dl"), Path(r"C:\tools\youzi-dl")],
    "VIDEO_UPDATER_JUHE_DIR")
VIDEOMERGER_DIR = _first_existing(
    [d / "VideoMerger" for d in _NEIGHBORS] + [Path(r"D:\tools\VideoMerger"),
                                               Path(r"C:\tools\VideoMerger")],
    "VIDEO_UPDATER_VIDEOMERGER_DIR")
TDL_EXE = _first_existing(
    [d / "tdl" / "tdl.exe" for d in _NEIGHBORS] + [Path(r"C:\tdl\tdl.exe")],
    "VIDEO_UPDATER_TDL_EXE") if not shutil.which("tdl") else _which("tdl")
# Telegram 下载器自带的频道搜索（messages.search）：关键词交给服务端筛，
# 不用把频道几千条历史整段导出再本地找——频道动辄几万条，整段导出既慢又会被限速。
TGSEARCH_EXE = _first_existing(
    [d / "telegram-downloader" / "bin" / "tgsearch.exe" for d in _NEIGHBORS]
    + [Path(r"D:\tools\telegram-downloader\bin\tgsearch.exe")],
    "VIDEO_UPDATER_TGSEARCH_EXE")


def _find_python() -> Path:
    """找一台机器上的 python.exe：环境变量 → 本机常见装法 → PATH。

    源码运行时子进程要用它；打包成 exe 后子进程用的是 exe 自己（见 `engine_cmd`），
    所以找不到也不影响 exe 正常跑，只是「外部脚本调试」这类边缘功能不可用。
    """
    env = os.environ.get("VIDEO_UPDATER_PYTHON") or os.environ.get("PYTHON")
    if env and Path(env).exists():
        return Path(env)
    local = Path(os.environ.get("LOCALAPPDATA") or "")
    candidates = [
        Path(r"C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe"),
        local / "Programs" / "Python" / "Python312" / "python.exe",
        local / "Programs" / "Python" / "Python311" / "python.exe",
        local / "Programs" / "Python" / "Python313" / "python.exe",
        Path(r"C:\Python312\python.exe"),
        Path(r"C:\Python311\python.exe"),
    ]
    for cand in candidates:
        with contextlib.suppress(OSError):
            if cand.exists():
                return cand
    found = shutil.which("python") or shutil.which("python3")
    if found:
        return Path(found)
    return Path(sys.executable)


PYTHON_EXE = _find_python()


def engine_cmd(*args: str) -> list[str]:
    """拼出「跑引擎命令行」的子进程命令。

    源码运行：`pythonw video_updater.py <args>`（用 pythonw 不闪黑框）；
    exe 运行：`OMIYRA.exe --engine <args>`（exe 自己就是解释器 + 脚本）。
    """
    if FROZEN:
        return [str(APP_EXE), "--engine", *args]
    exe = PYTHON_EXE
    pyw = exe.with_name("pythonw.exe")
    with contextlib.suppress(OSError):
        if pyw.exists():
            exe = pyw
    return [str(exe), str(TOOL_DIR / "video_updater.py"), *args]


FFMPEG_DEFAULT = Path(r"D:\ffmpeg-9.1-full_build\bin\ffmpeg.exe")
FFPROBE_DEFAULT = Path(r"D:\ffmpeg-9.1-full_build\bin\ffprobe.exe")

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".m4v", ".ts", ".webm", ".avi"}

CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
          "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}

ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def safe_name(text: str, limit: int = 90) -> str:
    text = ILLEGAL.sub("", str(text or "")).strip(" ._-")
    return text[:limit] or "未命名"


def new_episode_no(path, item: dict) -> int:
    """新素材该算第几集。

    素材名是「剧名-N.mp4」，末尾那个 -N 才是集数。不能把这个名字整串交给
    merge_core.parse_episode_number：剧名里带「第3期」「第2季」时它会先认到那个数字
    （`抖阴旅行性爱大比拼第3期-2` 会被认成第 3 集），于是成片名写 1-2、账本却记第 3 集，
    下次检查就变成「本地领先 1 集」的假警报。
    """
    stem = Path(str(path or "")).stem
    name = safe_name(item.get("name") or "")
    if name and stem.startswith(name):
        m = re.match(r"^[-_\s]*(\d{1,4})$", stem[len(name):])
        if m:
            return int(m.group(1))
    try:
        info = merge_core().parse_episode_number(stem)
        return int(getattr(info, "number", 0) or 0)
    except Exception:      # noqa: BLE001 —— 认不出就当没有集数
        return 0


def merged_file_span(item: dict) -> int:
    """按本程序的成片命名「剧名1-N.mp4」读出这部片子实际有几集，认不出返回 0。

    成片名是合并那一刻按「旧集数 + 新集数」写下的，是磁盘上最直接的事实；
    账本/存档里的 have_upto 只是二手记录，两者冲突时以文件名里的 N 为准。
    """
    raw = str(item.get("merged_file") or "")
    if not raw:
        return 0
    stem = Path(raw).stem
    name = safe_name(item.get("name") or "")
    if not name or not stem.startswith(name):
        return 0
    m = re.match(r"^1\s*-\s*(\d{1,4})$", stem[len(name):].strip())
    return int(m.group(1)) if m else 0


def reconcile_have_upto(item: dict, log: Optional[Callable] = None) -> int:
    """把「本地追到第几集」跟成片名对齐，返回修正后的集数。

    只修一种情况：剧名里带「第N期 / 第N季 / 第N部」时，那个 N 曾被当成集数记进
    have_upto（`抖阴旅行性爱大比拼第3期` 的 2 集片子记成 3 集），而成片名里的 1-N
    才是盘上真实集数。除此之外一律不动：记录比成片少不往上抬，源真跳号（账本里有
    洞）也不硬压——那会把已经合进成片的集当成没下过，下次又下一遍。
    """
    have = int(item.get("have_upto") or 0)
    span = merged_file_span(item)
    if not span or have <= span:
        return have
    # 剧名里那个数字正好等于记录的集数，才说明是"剧名数字被当集数"这一种错
    try:
        title_ep = int(getattr(merge_core().parse_episode_number(safe_name(item.get("name") or "")),
                               "number", 0) or 0)
    except Exception:      # noqa: BLE001
        title_ep = 0
    if title_ep != have:
        return have
    try:
        from engine import episodes as _ep
        rows = _ep.load(str(item.get("id") or ""))
    except Exception:      # noqa: BLE001
        rows = []
    if rows and len(rows) != span:
        return have
    item["have_upto"] = span
    if log:
        log(f"  集数修正：成片 {Path(str(item.get('merged_file'))).name} 只有 {span} 集，"
            f"本地原本记 {have} 集，已改为 {span}")
    try:
        from engine import episodes as _ep
        fixed = _ep.renumber_dense(str(item.get("id") or ""), span)
        if fixed and log:
            log(f"  集账本已按连续编号重排（{fixed} 集）")
    except Exception:      # noqa: BLE001 —— 账本修不了不影响追更
        pass
    return span


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024 or unit == "TB":
            return f"{num:.1f}{unit}" if unit != "B" else f"{int(num)}B"
        num /= 1024
    return f"{num:.1f}TB"


def human_duration(seconds: float) -> str:
    seconds = max(0, int(seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def read_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def read_json_checked(path: Path) -> tuple[object, bool]:
    """读 JSON 并如实报告成败。返回 (内容, 是否读到有效 JSON)。

    清单必须用这个而不是 `read_json(…, None)`：后者把"文件不存在"和
    "文件坏了"都变成 None，会被上层当成空配置写回磁盘，等于把清单抹掉。
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh), True
    except Exception:
        return None, False


def write_json(path: Path, data, durable: bool = False, keep_bak: bool = False) -> None:
    """写 JSON：临时文件 + 原子替换。

    `durable=True` 先把内容刷到磁盘再替换。不加的话断电/蓝屏后可能留下
    "替换已发生、内容还没落盘"的空文件——配置和状态这类"写坏了就麻烦"
    的文件必须用它（实测每次多 ~2 ms）；缓存、进度这类可重建的仍走快路径。

    `keep_bak=True` 写前把当前文件留成 `<name>.bak`（只留一份，上一版）。
    这样无论哪一次写坏，都能原地回退一步。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        if durable:
            fh.flush()
            os.fsync(fh.fileno())
    if keep_bak and path.exists():
        with contextlib.suppress(OSError):
            shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    os.replace(tmp, path)


class Logger:
    """同时写文件、控制台与 GUI 回调。"""

    def __init__(self, sink: Optional[Callable[[str], None]] = None) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.path = LOG_DIR / f"{datetime.now():%Y-%m-%d}.log"
        self.sink = sink
        self._lock = threading.Lock()

    def __call__(self, message: str = "") -> None:
        line = f"[{datetime.now():%H:%M:%S}] {message}"
        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        if self.sink:
            try:
                self.sink(line)
            except Exception:
                pass
        # pythonw（计划任务）下 sys.stdout 是 None，直接 print 会抛异常
        if sys.stdout is not None:
            with contextlib.suppress(Exception):
                print(line, flush=True)


class RunLock:
    """防止 GUI 手动检查与计划任务同时跑，避免两路同时合并同一个文件。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.acquired = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            pid = 0
            try:
                pid = int(self.path.read_text(encoding="utf-8").strip() or 0)
            except Exception:
                pid = 0
            if pid and pid_alive(pid):
                raise RuntimeError(f"已经有一个追更任务在运行（PID {pid}），本次跳过。")
            with contextlib.suppress(OSError):
                self.path.unlink()
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("ascii"))
        os.close(fd)
        self.acquired = True
        return self

    def __exit__(self, *exc):
        if self.acquired:
            with contextlib.suppress(OSError):
                self.path.unlink()
        return False


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong(0)
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------
# 实时运行状态：progress.json / runs.json
# 客户端只读这些文件，所以计划任务、命令行、窗口里触发的运行都能被同一个界面看到
# --------------------------------------------------------------------------
PROGRESS_FILE = TOOL_DIR / "progress.json"
RUNS_FILE = TOOL_DIR / "runs.json"
LOCK_FILE = TOOL_DIR / ".running.lock"
MAX_RUNS = 50


def load_progress() -> dict:
    data = read_json(PROGRESS_FILE, {})
    return data if isinstance(data, dict) else {}


def running_pid() -> int:
    """正在运行的追更任务 PID；锁文件里的进程确实还活着才算。"""
    try:
        raw = LOCK_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return 0
    pid = int(raw) if raw.isdigit() else 0
    return pid if pid_alive(pid) else 0


def latest_log_path() -> Optional[Path]:
    try:
        files = [p for p in LOG_DIR.glob("*.log") if p.is_file()]
    except OSError:
        return None
    if not files:
        return None
    return max(files, key=lambda p: p.stat().st_mtime)


def read_log_tail(path: Optional[Path], max_bytes: int = 400_000) -> str:
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            return fh.read()
    except OSError:
        return ""


def append_run_record(record: dict) -> None:
    runs = read_json(RUNS_FILE, [])
    if not isinstance(runs, list):
        runs = []
    runs.insert(0, record)
    write_json(RUNS_FILE, runs[:MAX_RUNS])


def load_runs() -> list[dict]:
    runs = read_json(RUNS_FILE, [])
    return runs if isinstance(runs, list) else []


class ProgressBoard:
    """把本轮运行的实时状态写到 progress.json（原子替换）。"""

    def __init__(self, mode: str = "full", dry_run: bool = False, total: int = 0) -> None:
        self._lock = threading.Lock()
        self._last = 0.0
        self.data = {
            "schema_version": PROGRESS_SCHEMA_VERSION,
            "pid": os.getpid(),
            "mode": mode,
            "dry_run": bool(dry_run),
            "started_at": now_text(),
            "updated_at": now_text(),
            "total": int(total),
            "index": 0,
            "done": 0,
            "global_pct": 0.0,
            "current": {},
            # ahead = 本地集数比源还多（源回退/换源后的错位），不能算进"已最新"
            "stats": {"ok": 0, "updated": 0, "failed": 0, "skipped": 0,
                      "new_episodes": 0, "ahead": 0},
            "items": [],
            "finished": False,
            "summary": "",
        }

    def _flush(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last < 0.4:
            return
        self._last = now
        self.data["updated_at"] = now_text()
        with contextlib.suppress(Exception):
            write_json(PROGRESS_FILE, self.data)

    def start(self) -> None:
        self._flush(force=True)

    def item_start(self, item: dict, pos: int) -> None:
        with self._lock:
            self.data["index"] = pos
            self.data["global_pct"] = (pos - 1) / max(1, self.data["total"])
            self.data["current"] = {
                "id": item.get("id"),
                "name": item.get("name") or "",
                "text": "检查更新…",
                "pct": 0.0,
            }
        self._flush(force=True)

    def set(self, fraction: float, text: str) -> None:
        with self._lock:
            cur = self.data.setdefault("current", {})
            cur["pct"] = max(0.0, min(1.0, float(fraction)))
            if text:
                cur["text"] = str(text)
            base = max(0, int(self.data["index"]) - 1)
            self.data["global_pct"] = (base + cur["pct"]) / max(1, self.data["total"])
        self._flush()

    def prefetch(self, fraction: float, text: str) -> None:
        """预读剧集页阶段：条目序号还没开始，只更新当前项和它的进度。"""
        with self._lock:
            cur = self.data.setdefault("current", {})
            cur["id"] = ""
            cur["name"] = "预读剧集页"
            cur["pct"] = max(0.0, min(1.0, float(fraction)))
            if text:
                cur["text"] = str(text)
        self._flush()

    def item_done(self, result: dict) -> None:
        status = str(result.get("status") or "ok")
        new = int(result.get("new") or 0)
        message = result.get("message") or ""
        ahead = message.startswith("本地领先")
        with self._lock:
            self.data["done"] = int(self.data["done"]) + 1
            stats = self.data["stats"]
            if status == "error":
                stats["failed"] += 1
            elif new:
                stats["updated"] += 1
                stats["new_episodes"] += new
            elif ahead:
                # 本地比源多：单列一桶，既不算失败也不算"已最新"
                stats["ahead"] += 1
            elif status == "skip":
                stats["skipped"] += 1
            else:
                stats["ok"] += 1
            self.data["items"].append({
                "id": result.get("id"),
                "name": result.get("name") or "",
                "status": status,
                "message": message,
                # Phase 1：给每部结果补一个稳定错误码，界面可按码区分"为什么没成功"。
                # 成功且有新集时为空串（不是错误，不需要码）。
                "code": errcodes.classify(status, message, new),
                "new": new,
                # 界面要「本地到第几集 / 源上最新第几集」，两个数字都带上
                "have": int(result.get("have") or 0),
                "latest": int(result.get("latest") or 0),
            })
            self.data["global_pct"] = self.data["done"] / max(1, self.data["total"])
            self.data["current"] = {}
        self._flush(force=True)

    def finish(self, summary: str = "") -> None:
        with self._lock:
            self.data["finished"] = True
            self.data["finished_at"] = now_text()
            self.data["summary"] = summary
            self.data["current"] = {}
            self.data["global_pct"] = 1.0
            snapshot = json.loads(json.dumps(self.data, ensure_ascii=False))
        self._flush(force=True)
        snapshot.pop("pid", None)
        append_run_record(snapshot)


def parse_log_progress(text: str) -> dict:
    """从日志末尾推断当前进度，给没写 progress.json 的进程兜底。"""
    info = {"index": 0, "total": 0, "name": "", "phase": "", "detail": ""}
    if not text:
        return info
    lines = text.splitlines()[-600:]
    head = re.compile(r"【(\d+)/(\d+)】(.+?)（")
    for line in lines:
        m = head.search(line)
        if m:
            info["index"] = int(m.group(1))
            info["total"] = int(m.group(2))
            info["name"] = m.group(3).strip()
    for line in reversed(lines):
        body = re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s?", "", line).strip()
        if not body:
            continue
        if "✓ 完成" in body:
            info["phase"], info["detail"] = "完成", body
            break
        if "合并" in body or "逐段" in body or "统一规格" in body:
            info["phase"], info["detail"] = "合并", body
            break
        if "下载第" in body or "集下载" in body or "分片" in body:
            info["phase"], info["detail"] = "下载", body
            break
        if body.startswith("发现") or "已是最新" in body or body.startswith("检查"):
            info["phase"], info["detail"] = "检查", body
            break
    if not info["detail"]:
        for line in reversed(lines):
            body = re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s?", "", line).strip()
            if body and not body.startswith("【"):
                info["detail"] = body
                break
    return info


# --------------------------------------------------------------------------
# 配置 / 状态
# --------------------------------------------------------------------------
def default_config() -> dict:
    ffmpeg = FFMPEG_DEFAULT if FFMPEG_DEFAULT.exists() else None
    ffprobe = FFPROBE_DEFAULT if FFPROBE_DEFAULT.exists() else None
    vm_config = read_json(VIDEOMERGER_DIR / "config.json", {}) if VIDEOMERGER_DIR.exists() else {}
    if vm_config.get("ffmpeg") and Path(vm_config["ffmpeg"]).exists():
        ffmpeg = Path(vm_config["ffmpeg"])
    if ffmpeg:
        candidate = ffmpeg.with_name("ffprobe.exe")
        if candidate.exists():
            ffprobe = candidate
    return {
        "version": 1,
        "settings": {
            # 这两个目录以前写死成开发机上的 F:\girls 和 Telegram 下载目录。
            # 换台机器就会指向一个不存在的盘（严重的会扫错目录），所以改成"用户目录下的常见位置"：
            # 新机第一次打开时由首启向导确认，老机器已存过的值不会被覆盖（load_config 用 setdefault）。
            "material_dir": str(Path.home() / "Downloads"),
            "library_dir": str(Path.home() / "Videos"),
            "daily_time": "09:00",
            "ffmpeg": str(ffmpeg or ""),
            "ffprobe": str(ffprobe or ""),
            "crf": 16,
            "preset": "medium",
            "use_nvenc": True,
            "delete_sources": True,
            "quality": "",
            # 一集内部同时拉几个分片（连接数预算）。多集并行时按集数均分，
            # 让总连接数大致不变：8 分片 ÷ 3 集 → 每集 2 路。
            "episode_jobs": 8,
            # v1.15.12：一部剧里**同时下载几集**。以前这里是 1（一集接一集），
            # 一部 20 集的剧等于排 20 次队；现在默认 3 路并行，仍是"下完再合并"。
            "episode_parallel": DEFAULT_EPISODE_PARALLEL,
            # 剧集页并发：实测同一批 208 个地址，6 路 30 秒、12 路 9.5 秒、20 路 7.4 秒，
            # 12 路是「快」和「不给站点压力」的平衡点
            "detail_workers": 12,
            # 「只检查」时同时处理几部（读页面+解析，剧集页已预读，纯内存操作）
            "check_workers": 4,
            # 「只检查」之后这么久内点「开始追更」，直接用上次的检查结果
            "reuse_check_minutes": 20,
            # 每轮追更结束后：回收站里的视频留着，其余彻底删除
            "purge_recycle_bin": True,
            # 追更自己产生的旧成片/下载素材怎么处理：
            # delete=直接删（不进回收站，省得每轮都要手动去清），recycle=丢进回收站
            "trash_mode": "delete",
            # 每轮结束后清 .work 里超过这么多小时的中间件（频道搜索 JSON、临时日志、HLS 缓存）
            "gc_keep_hours": 2,
            # 运行日志保留天数（logs\*.log）
            "log_keep_days": 30,
            # 清回收站时，把本工具过去丢进去的旧成片也一起彻底删（别人删的视频不动）
            "purge_own_videos": True,
            "telegram_limit": 1000,
            "telegram_near_span": 8,
            # 频道搜索（下载器自带的 messages.search）：一次要凑够多少条命中、
            # 单次最多等多久。命中里带整组相册，找集数够了；不用窗口翻历史。
            "telegram_search_limit": 100,
            "telegram_search_timeout": 60,
            # 全局搜认不出频道时最多翻几页（1=只搜第一页即旧行为；2=默认）。
            # 靠 tgsearch 的 nextCursor 续翻，翻一页只多一次请求，不扫历史。
            "telegram_search_pages": 2,
            # 一次追更最多补几集：频道里一下放出几十集时别一口气拉满带宽，
            # 剩下的下一轮接着补（0=不限）
            "telegram_max_per_run": 5,
            # v1.15.12：tdl download 的 -l/--limit（同时下载几个文件，tdl 默认只有 2）。
            # 一个频道一次放出 6 集时，这个值决定是两两走还是六路一起走。
            "telegram_download_tasks": 4,
            # v1.15.15：同一部剧在影库和 Telegram 两边都可能不是最新，双侧比数后
            # 用「更能补」的那一侧取片。关掉就退回旧行为：只看条目自己那一侧。
            "source_race": True,
            # 另一侧还没绑身份时，隔多久允许再搜一次同剧（Telegram 全局搜一次几秒，
            # 每轮都搜受不了；0=每次都试）
            "alt_lookup_hours": 12,
            # v1.15.16：每轮最多顺带认几个「对面」（本侧还有得补时也认）。
            # 存量老条目只绑了一侧，靠这个名额逐轮补齐；0=只在补不动时才认（1.15.15 旧口径）
            "alt_lookup_per_run": 3,
            "tgsearch_exe": str(TGSEARCH_EXE),
            "tdl_exe": str(TDL_EXE),
            "tdl_namespace": "default",
            "keep_season_folder": True,
            # U2：客户端开着时按「来源」各自的检查间隔自动查一次（单源、串行、只写索引库）。
            # 关掉它不影响每日定时那一轮；各来源间隔默认 0（=不单独检查），所以默认不会多出请求。
            "auto_source_check": True,
            # v1.13.0：每轮追更开跑前自动快照一次（索引库 + 清单），最多留 10 份，
            # 十分钟内已备过就跳过。备份失败不影响这一轮。
            "auto_backup": True,
            # v1.14.0：瞬时失败（会话库被占、站点抽风）当天能自愈，默认重试 2 次，
            # 退避 30/60/120 秒；写 0 仍然等于"一次不成就记失败"。
            "item_retries": DEFAULT_ITEM_RETRIES,
            # 成片小于这个字节数就当坏片（5 MB 起步；1 KB 会把空壳文件放过去）
            "min_output_bytes": DEFAULT_MIN_OUTPUT_BYTES,
            # 设置项默认值升级到第几版了（load_config 里一次性把"没动过的旧默认值"抬上来）
            "settings_rev": 1,
        },
        "items": [],
    }


# --------------------------------------------------------------------------
# 清单损坏保护（v1.13.0）
# 原来 load_config 读不出来就当成"首次运行"，用空配置写回磁盘——清单只要
# 出现半截、被占用、手改错一个字符，133 条就会被一份空清单替换，且没有
# 任何回退余地。现在分三种情况：文件不存在（首次运行，写默认值）、
# 文件正常、文件坏了（留证 + 试着用上一版 .bak 恢复，救不回来就只读运行，
# 绝不用空配置覆盖）。
# --------------------------------------------------------------------------
CONFIG_STATUS: dict = {"status": "ok", "detail": "", "broken": "", "used_bak": False}


def config_status() -> dict:
    """最近一次读清单的结果：ok / recovered（从 .bak 恢复）/ broken（只读运行）。"""
    return dict(CONFIG_STATUS)


def _stash_broken_config(tag: str = "") -> str:
    """把读不出来的清单留一份原名副本（不是移动：原文件留在原处，用户能看到）。

    返回副本路径；磁盘问题导致存不下来时返回空串。
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = f"-{tag}" if tag else ""
    broken = CONFIG_FILE.with_name(
        f"{CONFIG_FILE.stem}.broken-{stamp}{suffix}{CONFIG_FILE.suffix}")
    try:
        shutil.copy2(CONFIG_FILE, broken)
        return str(broken)
    except OSError:
        return ""


def _salvage_config() -> Optional[dict]:
    """清单坏了之后的抢救：先用上一版 .bak 顶上，失败就什么都不写。"""
    global CONFIG_STATUS
    bak = CONFIG_FILE.with_suffix(CONFIG_FILE.suffix + ".bak")
    payload, bak_ok = read_json_checked(bak) if bak.exists() else (None, False)
    broken = _stash_broken_config("read-fail")
    if bak_ok and isinstance(payload, dict):
        try:
            write_json(CONFIG_FILE, payload, durable=True)
        except OSError:
            payload, bak_ok = None, False
    if bak_ok and isinstance(payload, dict):
        CONFIG_STATUS = {
            "status": "recovered",
            "detail": f"清单读不出来，已用上一版恢复（.bak）。坏文件留证：{Path(broken).name or '未留存'}",
            "broken": broken,
            "used_bak": True,
        }
        config_note(f"清单损坏，已用 .bak 恢复；坏文件副本 {broken}")
        return payload
    CONFIG_STATUS = {
        "status": "broken",
        "detail": (f"清单读不出来且没有可用备份，本次只读运行、没有改动磁盘。"
                   f"坏文件副本：{Path(broken).name or '未留存'}"),
        "broken": broken,
        "used_bak": False,
    }
    config_note(f"清单损坏且无 .bak 可恢复，只读运行；坏文件副本 {broken}")
    return None


def load_config() -> dict:
    global CONFIG_STATUS
    cfg = None
    if CONFIG_FILE.exists():
        payload, ok = read_json_checked(CONFIG_FILE)
        if ok and isinstance(payload, dict):
            cfg = payload
        else:
            cfg = _salvage_config()
    if not isinstance(cfg, dict):
        if CONFIG_FILE.exists():
            cfg = default_config()          # 坏了且救不回来：只在内存里给默认值
        else:
            cfg = default_config()
            CONFIG_STATUS = {"status": "ok", "detail": "首次运行，已生成默认配置",
                             "broken": "", "used_bak": False}
            write_json(CONFIG_FILE, cfg, durable=True, keep_bak=False)
    cfg.setdefault("settings", {})
    base = default_config()["settings"]
    for key, val in base.items():
        cfg["settings"].setdefault(key, val)
    _upgrade_settings(cfg["settings"])
    cfg.setdefault("items", [])
    cfg["_rev"] = config_rev(cfg)
    return cfg


def _upgrade_settings(settings: dict) -> None:
    """把"用户没动过"的危险默认值抬到新默认值（一次性，只抬不改写用户的选择）。

    判定依据是值还等于旧默认值：0 次重试、1024 字节判坏片。用户真把某项
    调成别的数就不动它；抬过一次就记 `settings_rev`，之后不再重复。
    """
    try:
        rev = int(settings.get("settings_rev") or 0)
    except (TypeError, ValueError):
        rev = 0
    if rev >= 1:
        return
    try:
        retries = int(settings.get("item_retries"))
    except (TypeError, ValueError):
        retries = None
    if retries == _OLD_DEFAULT_ITEM_RETRIES:
        settings["item_retries"] = DEFAULT_ITEM_RETRIES
    try:
        floor = int(settings.get("min_output_bytes"))
    except (TypeError, ValueError):
        floor = None
    if floor is None or floor <= _OLD_DEFAULT_MIN_OUTPUT_BYTES:
        settings["min_output_bytes"] = DEFAULT_MIN_OUTPUT_BYTES
    settings["settings_rev"] = 1


class ConfigBusy(RuntimeError):
    """清单文件被另一个进程占着，锁没在超时内拿到。"""


CONFIG_LOCK = CONFIG_FILE.with_name(CONFIG_FILE.name + ".lock")


@contextlib.contextmanager
def config_lock(timeout: float = 8.0):
    """跨进程排他锁。

    GUI 和后台引擎是两个进程，都可能在同一时刻写 watchlist.json。
    没有锁时后写的一方整份覆盖前一方，条目的新增和进度更新会悄悄丢掉。
    这里用独占创建的锁文件；进程崩掉留下的陈旧锁（超过 90 秒没动）自动接管。
    """
    deadline = time.time() + timeout
    handle = -1
    while True:
        try:
            handle = os.open(str(CONFIG_LOCK), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(handle, f"{os.getpid()} {time.time():.0f}".encode("utf-8"))
            break
        except FileExistsError:
            age = 1e9
            with contextlib.suppress(OSError):
                age = time.time() - CONFIG_LOCK.stat().st_mtime
            if age > 90:
                with contextlib.suppress(OSError):
                    CONFIG_LOCK.unlink()
                continue
            if time.time() > deadline:
                raise ConfigBusy(f"清单锁被占用超过 {timeout:.0f} 秒：{CONFIG_LOCK}")
            time.sleep(0.05)
    try:
        yield
    finally:
        if handle >= 0:
            with contextlib.suppress(OSError):
                os.close(handle)
        with contextlib.suppress(OSError):
            CONFIG_LOCK.unlink()


def config_note(message: str) -> None:
    """清单写入的异常情况记一笔：不打断主流程，但必须留痕。"""
    with contextlib.suppress(OSError):
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "config-warnings.log", "a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n")


def config_rev(cfg: dict) -> int:
    try:
        return int(cfg.get("rev") or 0)
    except (TypeError, ValueError):
        return 0


def union_items(disk_items: list, mem_items: list) -> list:
    """按 id 合并两份清单：同 id 以内存为准，磁盘独有的（别处新加的）保留。

    只在「界面整份写回」时用：界面是用户意图的权威，但磁盘上可能已经有
    后台刚记下的新条目，不能因为内存快照旧就把它一起抹掉。
    """
    mem_by_id = {str(i.get("id")): i for i in mem_items if isinstance(i, dict)}
    out: list = []
    seen: set = set()
    for disk_item in disk_items:
        if not isinstance(disk_item, dict):
            continue
        key = str(disk_item.get("id"))
        out.append(mem_by_id.get(key, disk_item))
        seen.add(key)
    for mem_item in mem_items:
        if not isinstance(mem_item, dict):
            continue
        key = str(mem_item.get("id"))
        if key not in seen:
            out.append(mem_item)
            seen.add(key)
    return out


def save_config(cfg: dict, keep_disk_settings: bool = False) -> None:
    """写回清单。

    `keep_disk_settings=True` 时 settings 以磁盘上的为准——引擎/后台子进程收尾
    写回必须用它：否则会拿进程启动时读到的旧 settings（比如 `daily_time=09:00`）
    把 GUI 刚改的「每日定时」盖回去，表现就是「设完定时，重开又变回 9 点」。
    清单条目（items）仍按内存里的写，那是后台真正在更新的内容。

    写入保护（Phase 0.1）：跨进程锁 + 修订号自增 + 临时文件原子替换。
    界面整份写回时若发现磁盘修订号比内存新，先按 id 做并集，防止
    「后台刚记下的新条目被界面旧快照抹掉」。
    """
    payload = {k: v for k, v in cfg.items() if not str(k).startswith("_")}
    try:
        with config_lock():
            disk, disk_ok = read_json_checked(CONFIG_FILE)
            if CONFIG_FILE.exists() and not disk_ok:
                # 磁盘上那份已经读不出来：写之前先留一份原名副本，
                # 免得这次覆盖之后再也找不回原来的内容
                broken = _stash_broken_config("before-save")
                config_note(f"写清单前发现磁盘清单已损坏（副本 {broken}），按内存内容写入")
            disk = disk if isinstance(disk, dict) else {}
            disk_rev = config_rev(disk)
            if keep_disk_settings:
                if isinstance(disk.get("settings"), dict):
                    payload["settings"] = disk["settings"]
            else:
                try:
                    mem_rev = int(cfg.get("_rev") or 0)
                except (TypeError, ValueError):
                    mem_rev = 0
                if mem_rev and disk_rev and mem_rev != disk_rev:
                    config_note(
                        f"清单版本不一致（内存 {mem_rev} / 磁盘 {disk_rev}），"
                        f"按 id 合并后写入 {len(payload.get('items') or [])} 条"
                    )
                    payload["items"] = union_items(
                        list(disk.get("items") or []), list(payload.get("items") or [])
                    )
            payload["rev"] = disk_rev + 1
            write_json(CONFIG_FILE, payload, durable=True, keep_bak=True)
    except ConfigBusy as exc:
        config_note(f"写清单拿不到锁，降级为无锁写入：{exc}")
        disk = read_json(CONFIG_FILE, None)
        disk = disk if isinstance(disk, dict) else {}
        if keep_disk_settings and isinstance(disk.get("settings"), dict):
            payload["settings"] = disk["settings"]
        payload["rev"] = config_rev(disk) + 1
        write_json(CONFIG_FILE, payload, durable=True, keep_bak=True)
    cfg["rev"] = payload["rev"]
    cfg["_rev"] = payload["rev"]


def delete_item(item_id: str, cfg: Optional[dict] = None) -> bool:
    """从磁盘清单里精确删掉一条（用户主动删除）。

    必须走这里、而不是改完内存再整份 save_config：整份覆盖会把别处
    （后台子进程 / CLI）刚写进去的条目一起抹掉。
    """
    if isinstance(cfg, dict):
        cfg["items"] = [i for i in cfg["items"] if str(i.get("id")) != str(item_id)]
    removed = False
    try:
        with config_lock():
            disk, disk_ok = read_json_checked(CONFIG_FILE)
            if CONFIG_FILE.exists() and not disk_ok:
                # 读不出来的清单不能当"没有这条"处理，更不能写回去
                config_note(f"删除条目 {item_id} 时清单已损坏，未改动磁盘")
                return False
            if isinstance(disk, dict):
                items = list(disk.get("items") or [])
                kept = [i for i in items if str(i.get("id")) != str(item_id)]
                if len(kept) != len(items):
                    disk["items"] = kept
                    disk["rev"] = config_rev(disk) + 1
                    write_json(CONFIG_FILE, disk, durable=True, keep_bak=True)
                    removed = True
                    if isinstance(cfg, dict):
                        cfg["rev"] = disk["rev"]
                        cfg["_rev"] = disk["rev"]
    except ConfigBusy as exc:
        config_note(f"删除条目 {item_id} 拿不到锁：{exc}")
        return False
    return removed


def load_state() -> dict:
    state = read_json(STATE_FILE, {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("items", {})
    state.setdefault("last_run", "")
    state.setdefault("last_summary", "")
    return state


def save_state(state: dict) -> None:
    write_json(STATE_FILE, state, durable=True, keep_bak=True)


def new_item(name: str, **kw) -> dict:
    item = {
        "id": f"{int(time.time() * 1000):x}-{abs(hash(name)) % 100000:05d}",
        "name": name,
        "kind": "youzi",
        "enabled": False,
        "url": "",
        "source_id": "youzi",
        # 同一部剧在其他源上的地址（自动匹配时存下来，检查时谁的集数最全用谁）
        "sources": [],
        "sources_at": "",
        "season": 1,
        "merged_file": "",
        "have_upto": 0,
        "material_dir": "",
        "output_dir": "",
        "auto_merge": True,
        "match": "",
        "telegram_chat": "",
        # 不限频道时（telegram_chat 留空）自动发现的全部来源频道：
        # [{"chat": "t.me/x", "chat_id": -100…, "title": "频道名"}]，检查/下载按集并集
        "telegram_chats": [],
        "last_message_id": 0,
        # v1.15.15：另一侧的身份（同一部剧影库和 Telegram 都有时，谁有更新用谁）。
        # {"catalog": {...}, "telegram": {...}}；source_race 是每轮比数的快照，供界面/排查看
        "alt": {},
        "alt_lookup": {},
        "source_race": {},
        "side_used_at": "",
        "last_check": "",
        "last_result": "",
        "note": "",
    }
    item.update(kw)
    return item


# --------------------------------------------------------------------------
# 成片库：从文件名解析剧名与集数（复用 VideoMerger 的解析规则）
# --------------------------------------------------------------------------
def merge_core():
    if str(VIDEOMERGER_DIR) not in sys.path:
        sys.path.insert(0, str(VIDEOMERGER_DIR))
    import merge_core as core  # noqa: PLC0415
    return core


def season_from_name(text: str) -> int:
    # 站内季名可能是「第2季」「第 2 季」「第三季」，空格要容忍
    m = re.search(r"第\s*([一二三四五六七八九十\d]+)\s*季", text or "")
    if m:
        raw = m.group(1)
        if raw.isdigit():
            return int(raw)
        return CN_NUM.get(raw, 0)
    m = re.search(r"\bS(\d{1,2})\b", text or "", re.I)
    if m:
        return int(m.group(1))
    return 0


def strip_season(text: str) -> str:
    text = re.sub(r"第[一二三四五六七八九十\d]+季", "", text or "")
    text = re.sub(r"\bS\d{1,2}\b", "", text, flags=re.I)
    return text.strip(" -_·.。")


def parse_merged_file(path: Path) -> Optional[dict]:
    """把「剧名1-15.mp4」拆成剧名 / 起集 / 止集 / 季。只认已有区间的成片。"""
    core = merge_core()
    info = core.parse_episode_number(path.stem)
    if info.number is None or info.number_end is None:
        return None
    base = info.series_base or strip_season(info.base)
    if not base:
        return None
    season = season_from_name(info.base) or season_from_name(info.season or "") or 1
    return {
        "name": base,
        "search_name": strip_season(base) or base,
        "start": min(info.number, info.number_end),
        "end": max(info.number, info.number_end),
        "season": season,
        "path": str(path),
    }


# 成片库按目录缓存：一次运行里 reconcile / dedupe / 扫描会反复走同一批目录，
# 目录没变（mtime 没动）就直接用上次解析出来的结果。文件越攒越多时这一步最省时间。
_LIB_DIR_CACHE: dict[str, tuple[float, list[dict]]] = {}


def _scan_one_dir(folder: Path) -> list[dict]:
    try:
        stamp = folder.stat().st_mtime
    except OSError:
        return []
    key = str(folder)
    hit = _LIB_DIR_CACHE.get(key)
    if hit and abs(hit[0] - stamp) < 1e-6:
        return hit[1]
    rows: list[dict] = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    for entry in entries:
        if entry.is_file() and entry.suffix.lower() in VIDEO_EXTS:
            parsed = parse_merged_file(entry)
            if parsed:
                rows.append(parsed)
    _LIB_DIR_CACHE[key] = (stamp, rows)
    return rows


def scan_library(library_dir: Path, max_depth: int = 2) -> list[dict]:
    """扫描成片库，返回带集数区间的成片（同一部剧取集数最大的那个文件）。"""
    found: list[dict] = []
    if not library_dir.exists():
        return found
    stack = [(library_dir, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir() and depth < max_depth:
                stack.append((entry, depth + 1))
        found.extend(_scan_one_dir(folder))
    best: dict[str, dict] = {}
    for item in found:
        key = f"{item['name']}|{item['season']}"
        old = best.get(key)
        if old is None or item["end"] > old["end"]:
            best[key] = item
    result = sorted(best.values(), key=lambda x: x["path"])
    return result


def refresh_item_from_file(item: dict) -> None:
    path = Path(item.get("merged_file") or "")
    if not path.exists():
        return
    parsed = parse_merged_file(path)
    if not parsed:
        return
    item["name"] = item.get("name") or parsed["name"]
    item["have_upto"] = max(int(item.get("have_upto") or 0), parsed["end"])
    item["output_dir"] = item.get("output_dir") or str(path.parent)
    item["season"] = int(item.get("season") or parsed["season"] or 1)


def reconcile_items(cfg: dict, library: Optional[Path] = None,
                    log: Optional[Callable] = None) -> list[dict]:
    """把清单跟磁盘对账：成片在文件管理器里被改名后，条目接回真实的那个文件。

    只在原路径已经不存在时才动，找的是同目录（或名字高度相似）、集数没变少的成片；
    找不到就保持原样，绝不拿别的文件凑数。
    """
    items = [i for i in cfg["items"] if i.get("kind") != "telegram"]
    alive: set[str] = set()
    missing: list[dict] = []
    for item in items:
        raw = str(item.get("merged_file") or "")
        if not raw:
            continue
        path = Path(raw)
        if path.is_file():
            with contextlib.suppress(OSError):
                alive.add(str(path.resolve()))
        else:
            missing.append(item)
    if not missing:
        return []
    lib = Path(library or cfg["settings"].get("library_dir") or "")
    pool = scan_library(lib) if lib and lib.exists() else []
    if not pool:
        return []

    changes: list[dict] = []
    for item in missing:
        base = normalize_title(strip_season(item.get("name") or "") or item.get("name") or "")
        want_dir = str(item.get("output_dir") or "")
        have = int(item.get("have_upto") or 0)
        best = None
        for row in pool:
            key = str(Path(row["path"]).resolve())
            if key in alive:
                continue
            new_base = normalize_title(row["name"])
            score = name_similarity(strip_season(item.get("name") or "") or item.get("name") or "",
                                    row["name"], loose=True)
            if score < 0.72:            # 名字差太多的一律不认，避免认错成别的剧
                continue
            if int(row["end"]) < have:      # 集数变少的多半是别的文件
                continue
            same_dir = bool(want_dir) and Path(row["path"]).parent == Path(want_dir)
            rank = (1 if same_dir else 0, round(score, 4), int(row["end"]))
            if best is None or rank > best[0]:
                best = (rank, row, score)
        if not best:
            continue
        _rank, row, score = best
        old = str(item.get("merged_file") or "")
        item["merged_file"] = row["path"]
        item["output_dir"] = str(Path(row["path"]).parent)
        item["have_upto"] = max(have, int(row["end"]))
        # 名字也跟上，但不许因此丢掉「第几季」（季名单独存着，改了反而乱）
        if (score >= 0.85
                and int(item.get("season") or 1) == int(row.get("season") or 1)
                and season_from_name(item.get("name") or "") == 0
                and season_from_name(row["name"]) == 0):
            item["name"] = row["name"]
        alive.add(str(Path(row["path"]).resolve()))
        changes.append({"id": item["id"], "name": item.get("name"), "old": old,
                        "new": row["path"], "score": round(score, 2)})
        if log:
            log(f"  成片已按磁盘更新：{Path(old).name} → {Path(row['path']).name}")
    return changes


CARRY_FIELDS = ("url", "source_id", "source_title", "sources", "sources_at", "match",
                "telegram_chat", "last_message_id", "season", "note", "last_result",
                # v1.15.15 双侧比数的产物：合并重复条目时别把对面身份丢掉
                "alt", "alt_lookup", "source_race")


def same_edition(a: str, b: str, a_season: int = 0, b_season: int = 0) -> bool:
    """两条名字说的是不是「同一版」——只看版本标记和季号，不看到底像不像。

    「韵母攻略2018版」和「韵母攻略2048版」字面像 0.89，但基名相同、版本标记不同，
    是两部片子；「第二季」和没写季的也不是同一季。这类情况相似度再高也不能当成
    同一部，否则第二季会被当成第一季的重复条目直接拦在门外。

    a_season / b_season 留给调用方：条目的季号存在 season 字段里、名字里可能没写，
    有权威值时按它算，比从名字里猜更准。
    """
    a_base, a_tag = split_title_tag(a or "")
    b_base, b_tag = split_title_tag(b or "")
    a_key, b_key = normalize_title(a_base), normalize_title(b_base)
    a_tag, b_tag = normalize_title(a_tag), normalize_title(b_tag)
    if a_key and a_key == b_key:
        if a_tag and b_tag and a_tag != b_tag:
            return False
        # 没写季号就是第 1 季：「X第二季」和「X」不是同一季
        a_sea = int(a_season or 0) or season_from_name(a or "") or 1
        b_sea = int(b_season or 0) or season_from_name(b or "") or 1
        if a_sea != b_sea:
            return False
    return True


# 「上篇 / 下篇 / 番外 / 特别篇」这类分卷词：`split_title_tag` 故意不当版本标记，
# 于是「X番外」和「X」的基名不同、`same_edition` 就管不到它们（它只在基名相同时判季与版）。
# 自动认对面必须自己再判一次：名字带分卷词的那一侧，对面标题也得带同一个词。
PART_MARKERS = ("番外", "上篇", "下篇", "中篇", "特别篇", "特辑", "前传", "外传", "剧场版")


def part_markers(text: str) -> frozenset:
    """名字里出现的分卷词集合（v1.15.18）。"""
    body = text or ""
    return frozenset(m for m in PART_MARKERS if m in body)


def side_edition_ok(orig: str, cand_title: str, want_season: int = 0) -> bool:
    """自动认对面时的「同版」闸门（v1.15.18）：季号按**对面自己的名字**算，分卷词必须一致。

    老写法把同一部剧的季号同时当成对面的季号（`same_edition(orig, title, want, want)`），
    于是「母上攻略第二季」会认上「母上攻略」——对面是基础剧，集数还更多，
    下一轮整轮走对面取片，等于把第一季的集往第二季成片里合。实测 143 条里踩了 10 条。
    """
    if part_markers(orig) != part_markers(cand_title):
        return False
    want = int(want_season or 0) or season_from_name(orig or "") or 1
    got = season_from_name(cand_title or "") or 1
    if want != got:
        return False
    return same_edition(orig, cand_title, want, got)


def find_same_item(cfg: dict, name: str, season: int = 0,
                   exclude_id: str = "") -> tuple[Optional[dict], float]:
    """清单里是不是已经有同一部剧（写法不同也算）。返回 (条目, 相似度)。

    添加条目之前过一道：同一部剧同一季不该重复加，否则会变成两条各追一半。
    归一化后同名直接算 1.0；其余按 name_similarity 判，≥0.92 认为同一部。
    季号不同视为两部作品，各追各的。season 传 0 表示调用方不知道季号，
    这时按名字里的「第2季」算——漏传也不会把第二季认成第一季。
    """
    want = normalize_title(strip_season(name or "")) or normalize_title(name or "")
    want_season = int(season or 0) or season_from_name(name or "") or 1
    best: Optional[dict] = None
    best_score = 0.0
    for item in cfg.get("items") or []:
        if exclude_id and item.get("id") == exclude_id:
            continue
        # 条目没写 season（老数据 / 手工加的）时按名字里的「第2季」算，别一律当第 1 季
        item_season = int(item.get("season") or 0) or season_from_name(item.get("name") or "") or 1
        if item_season != want_season:
            continue
        other = item.get("name") or ""
        if not same_edition(name or "", other, want_season, item_season):
            continue
        got = normalize_title(strip_season(other))
        if want and got and (want == got or want == normalize_title(other)):
            return item, 1.0
        score = name_similarity(name or "", other)
        if score > best_score:
            best, best_score = item, score
    if best is not None and best_score >= 0.92:
        return best, best_score
    return None, 0.0


def find_similar_item(cfg: dict, name: str, season: int = 0,
                      floor: float = 0.5, ceil: float = 0.92) -> tuple[Optional[dict], float]:
    """清单里有没有名字相近、但又不完全同的条目——只用来提示核对，不做拦截。

    「黄果版 / 51版」这类版本标记按设计算另一版，不并条目；但用户很可能就是想追同一部，
    所以添加前把相近的那条摆出来，让他自己决定是新建还是去编辑已有的。

    两种名字不算「相近」，直接不提示：季号不同（第二季 vs 第一季）、版本标记不同
    （2018版 vs 2048版）。它们是两部片子，提示了只会让人以为系统认错。
    所以这里以 score_title 为准——它认得出版本/分卷差异，返回 0.3 表示另一版；
    不再拿字面相似度把它抬回 0.76。
    """
    want_season = int(season or 0) or season_from_name(name or "") or 1
    want_base, _ = split_title_tag(name or "")
    want_key = normalize_title(strip_season(want_base) or want_base or "")
    best: Optional[dict] = None
    best_score = 0.0
    for item in cfg.get("items") or []:
        item_season = int(item.get("season") or 0) or season_from_name(item.get("name") or "") or 1
        if item_season != want_season:
            continue
        other = item.get("name") or ""
        if not same_edition(name or "", other, want_season, item_season):
            continue
        score = score_title(name or "", other)
        if score <= 0.35:            # 另一版 / 另一季，别当相近提示
            continue
        score = max(score, name_similarity(name or "", other))
        # 不是一个基名的两条（例如「母姐攻略完整版」与「韵母攻略黄果版」字面像 0.57）
        # 只是巧合，不该提示；真写错字的同剧名字字面相似度通常更高。
        other_base, _ = split_title_tag(other)
        other_key = normalize_title(strip_season(other_base) or other_base or "")
        floor_here = max(floor, 0.75) if (want_key and other_key and want_key != other_key) else floor
        if best_score < score < ceil and score >= floor_here:
            best, best_score = item, score
    if best is not None and best_score >= floor:
        return best, best_score
    return None, 0.0


def dedupe_items(cfg: dict, log: Optional[Callable] = None) -> list[dict]:
    """合并「同一部剧、同一季、本来就是一个文件」的重复条目。

    改名之后再做一次扫描，很容易留下「旧名空壳 + 新名实体」两份。这里把这种成对的
    合成一条：保留能继续追更的那条，名字和路径跟磁盘上的真实文件走。
    两个文件都真实存在、或者两边都配了源的，一律不动。
    """
    items = cfg["items"]
    buckets: dict[str, list[dict]] = {}
    for idx, item in enumerate(items):
        raw = str(item.get("merged_file") or "")
        if not raw or item.get("kind") == "telegram":
            continue
        parent = str(Path(raw).parent).lower()
        buckets.setdefault(parent, []).append(item)

    removed: list[dict] = []
    dropped_ids: set[str] = set()
    for rows in buckets.values():
        for i in range(len(rows)):
            keep = rows[i]
            if keep["id"] in dropped_ids:
                continue
            for j in range(i + 1, len(rows)):
                other = rows[j]
                if other["id"] in dropped_ids:
                    continue
                pa = Path(str(keep.get("merged_file") or ""))
                pb = Path(str(other.get("merged_file") or ""))
                if pa.is_file() and pb.is_file():
                    continue                      # 两个真实文件都在，不动
                if int(keep.get("season") or 1) != int(other.get("season") or 1):
                    continue
                score = name_similarity(keep.get("name") or "", other.get("name") or "")
                if score < 0.92:
                    continue
                if abs(int(keep.get("have_upto") or 0) - int(other.get("have_upto") or 0)) > 2:
                    continue
                if keep.get("url") and other.get("url"):
                    continue                      # 两边都配了源：用户有意的多版本
                # 谁留下：能追更的 > 文件还在的 > 排前面的
                rank_a = (1 if keep.get("url") else 0, 1 if pa.is_file() else 0)
                rank_b = (1 if other.get("url") else 0, 1 if pb.is_file() else 0)
                if rank_b > rank_a:
                    keep, other = other, keep
                    pa, pb = pb, pa
                if not keep.get("url"):
                    for field in CARRY_FIELDS:
                        if not keep.get(field) and other.get(field):
                            keep[field] = other[field]
                if other.get("enabled"):
                    keep["enabled"] = True
                keep["have_upto"] = max(int(keep.get("have_upto") or 0),
                                        int(other.get("have_upto") or 0))
                if pb.is_file() and not pa.is_file():
                    keep["merged_file"] = str(pb)
                    keep["output_dir"] = str(pb.parent)
                    if not keep.get("url"):        # 纯本地条目，名字跟磁盘走
                        keep["name"] = other.get("name")
                elif pa.is_file() and not keep.get("output_dir"):
                    keep["output_dir"] = str(pa.parent)
                # 集数一律以磁盘上那个文件为准，别让旧记录虚高
                final = Path(str(keep.get("merged_file") or ""))
                if final.is_file():
                    parsed = parse_merged_file(final)
                    if parsed:
                        keep["have_upto"] = int(parsed["end"])
                dropped_ids.add(other["id"])
                removed.append({"kept": keep.get("name"), "dropped": other.get("name"),
                                "file": Path(str(keep.get("merged_file") or "")).name})
                if log:
                    log(f"  重复条目已合并：「{other.get('name')}」并入「{keep.get('name')}」")
    if removed:
        cfg["items"] = [i for i in items if i["id"] not in dropped_ids]
    return removed


# --------------------------------------------------------------------------
# 检查结果
# --------------------------------------------------------------------------
@dataclass
class EpisodeRef:
    index: int
    name: str
    url: str
    locked: bool = False
    episode_id: int = 0
    duration: int = 0


@dataclass
class CheckResult:
    latest: int = 0
    episodes: list[EpisodeRef] = field(default_factory=list)
    title: str = ""
    note: str = ""
    error: str = ""
    new_messages: list[dict] = field(default_factory=list)
    # 频道类源：这批消息里最新的消息 ID（用于记基线，别和集数混在一起）
    latest_msg: int = 0
    # 多源：这次实际选中的源（集数最全的那个）与其余候选的集数
    source_id: str = ""
    source_url: str = ""
    source_title: str = ""
    others: list[dict] = field(default_factory=list)
    # P1（v1.15.13）：
    # `pending_manual` 集号冲突挂起——同一集读出两个集号、按标题也判不出谁的，
    #   这些**不进集表、不下载、不动原成片**，挂「待人工」等用户自己看。
    # `missing` 缺集清单——1..latest 里统一搜索没见到的集号（与统一搜索同源，
    #   不再由别处另算一遍，避免界面和日志两个数字）。
    pending_manual: list[dict] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)
    coverage: dict = field(default_factory=dict)


# --------------------------------------------------------------------------
# 检查结果复用
# 刚点过「只检查」，紧接着点「开始追更」时不必把 100 多部重新查一遍：
# 把每条的上次检查结果（集数、每集地址）落到 check_cache.json，
# 在 settings.reuse_check_minutes（默认 20 分钟）内直接拿来用。
# --------------------------------------------------------------------------
CHECK_CACHE_FILE = TOOL_DIR / "check_cache.json"
_CHECK_CACHE: dict[str, dict] = {}
_CHECK_CACHE_LOADED = False


def reuse_minutes(cfg: Optional[dict] = None) -> int:
    settings = (cfg or {}).get("settings") or {}
    try:
        return max(0, int(settings.get("reuse_check_minutes", 20)))
    except (TypeError, ValueError):
        return 20


def _check_key(item: dict) -> str:
    """链接或季号改了就不再复用（改了多少就查多少）。"""
    return "|".join([
        str(item.get("id") or ""),
        normalize_series_url(item.get("url") or ""),
        str(int(item.get("season") or 0)),
    ])


def _load_check_cache() -> None:
    global _CHECK_CACHE, _CHECK_CACHE_LOADED
    if _CHECK_CACHE_LOADED:
        return
    _CHECK_CACHE_LOADED = True
    data = read_json(CHECK_CACHE_FILE, None)
    if isinstance(data, dict) and isinstance(data.get("items"), dict):
        _CHECK_CACHE = {k: v for k, v in data["items"].items() if isinstance(v, dict)}


def clear_check_cache() -> None:
    global _CHECK_CACHE, _CHECK_CACHE_LOADED
    _CHECK_CACHE = {}
    _CHECK_CACHE_LOADED = True
    with contextlib.suppress(OSError):
        CHECK_CACHE_FILE.unlink()


def save_check_result(item: dict, result: "CheckResult") -> None:
    if result.error or not result.episodes or item.get("kind") == "telegram":
        return
    _load_check_cache()
    _CHECK_CACHE[_check_key(item)] = {
        "at": time.time(),
        "latest": int(result.latest or 0),
        "episodes": [asdict(e) for e in result.episodes],
        "title": result.title,
        "note": result.note,
        "source_id": result.source_id,
        "source_url": result.source_url,
        "source_title": result.source_title,
        "others": list(result.others or []),
    }
    with contextlib.suppress(Exception):
        write_json(CHECK_CACHE_FILE, {"at": time.time(), "items": _CHECK_CACHE})


def cached_check_result(item: dict, cfg: Optional[dict] = None,
                        minutes: Optional[int] = None) -> Optional["CheckResult"]:
    """TTL 内同一条目的检查结果；过期、改过链接或没查过都返回 None。"""
    _load_check_cache()
    row = _CHECK_CACHE.get(_check_key(item))
    if not isinstance(row, dict):
        return None
    limit = (reuse_minutes(cfg) if minutes is None else minutes) * 60
    if limit <= 0:
        return None
    age = time.time() - float(row.get("at") or 0)
    if age < 0 or age > limit:
        return None
    try:
        episodes = [EpisodeRef(**e) for e in (row.get("episodes") or [])]
    except (TypeError, ValueError):
        return None
    if not episodes:
        return None
    return CheckResult(
        latest=int(row.get("latest") or 0), episodes=episodes,
        title=row.get("title") or "", note=row.get("note") or "",
        source_id=row.get("source_id") or "", source_url=row.get("source_url") or "",
        source_title=row.get("source_title") or "",
        others=list(row.get("others") or []))



# --------------------------------------------------------------------------
# 聚合影库：检查与下载
# --------------------------------------------------------------------------
_juhe_ready = False


def juhe_catalog():
    global _juhe_ready
    if str(JUHE_DIR) not in sys.path:
        sys.path.insert(0, str(JUHE_DIR))
    from juhe.catalog import CatalogService  # noqa: PLC0415
    from juhe.config import Settings  # noqa: PLC0415
    if not _juhe_ready:
        _juhe_ready = True
    return CatalogService(Settings())


# 剧集页结果缓存：一次运行里同一地址只请求一次（清单里同名剧不同条目会共用）。
_DETAIL_CACHE: dict[tuple[str, str], tuple[float, object]] = {}
_DETAIL_ERRORS: dict[tuple[str, str], str] = {}
_DETAIL_TTL = 900.0

# 片源显示名（界面上「来源」列与日志共用）
SRC_LABELS = {"youzi": "柚子短剧", "yeguo": "野果短剧", "localhttp": "本机片源"}

# 各片源的域名。手填/粘贴链接时最常出的错是：链接是野果的，来源还留在柚子，
# 于是用柚子的解析器去读野果的页面，页面能打开但一集都解析不出来。
SRC_DOMAINS = {"youzi": ("youzidj.com",), "yeguo": ("yeguodj.com",)}


def source_id_of_url(url: str) -> str:
    """从剧集页地址判断它属于哪个源；判断不出来返回空串。"""
    text = (url or "").strip().lower()
    if not text:
        return ""
    for sid, domains in SRC_DOMAINS.items():
        for dom in domains:
            if dom in text:
                return sid
    return ""


def site_of_url(url: str) -> str:
    """候选表「站点 / 频道」列：真实站点 + 站内定位，而不是来源品牌名。

    以前这一列直接抄了「来源」（`SRC_LABELS`），于是两列永远一样（都是「柚子短剧」），
    用户看到的是同一句话说两遍。真正能区分候选的是**它在哪个站、站内哪一页**：
    `youzidj.com/dramas/floor-33` / `yeguodj.com/drama/detail/4775`。
    只留"能定位到这一部"的那几段路径，短到能整列读完。
    """
    text = (url or "").strip()
    if not text:
        return ""
    try:
        sp = urlsplit(text)
    except ValueError:
        return text[:80]
    host = (sp.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    segs = [seg for seg in (sp.path or "").split("/") if seg]
    if not host:
        return "/".join(segs) or text[:80]
    keep = 2 if "/dramas/" in (sp.path or "") else 3
    tail = "/".join(segs[:keep])
    return f"{host}/{tail}" if tail else host


def fix_item_source(item: dict) -> str:
    """条目链接属于哪个源，就把 source_id 纠正成那个源。返回被改成的源（没改返回空串）。"""
    want = source_id_of_url(item.get("url") or "")
    if not want or want == item.get("source_id"):
        return ""
    item["source_id"] = want
    item["sources"] = []          # 候选池是按源缓存的，源换了要重新找
    item["sources_at"] = ""
    return want


# --------------------------------------------------------------------------
# 双侧比数（v1.15.15）：同一部剧影库和 Telegram 都可能不是最新，谁更能补用谁
#
# 以前 `kind` 是条目的「唯一身份」：是 Telegram 就永远只查频道，是影库就永远只查页面，
# 两边各查各的、从不比。于是「影库停在第 12 集、频道已经放到第 15 集」这种常见情况，
# 条目会一直停在 12 集。现在 `kind` 只是「这次用哪一侧取片」，另一侧的身份存在
# `item["alt"]` 里（`{"catalog": {...}, "telegram": {...}}`），每轮两边各出一份集数再比。
# --------------------------------------------------------------------------
SIDE_LABELS = {"catalog": "聚合影库", "telegram": "Telegram"}
SIDES = ("catalog", "telegram")
# 每一侧的身份字段：切侧时这两组字段整组搬进/搬出 item["alt"]，旧字段语义不变（旧版本读到 alt 直接忽略）
SIDE_FIELDS = {
    "catalog": ("source_id", "url", "source_title", "sources", "sources_at"),
    "telegram": ("telegram_chat", "telegram_chats", "tg_chat_id", "last_message_id", "match"),
}
SIDE_BLANK = {
    "catalog": {"source_id": "youzi", "url": "", "source_title": "", "sources": [],
                "sources_at": ""},
    "telegram": {"telegram_chat": "", "telegram_chats": [], "tg_chat_id": None,
                 "last_message_id": 0, "match": ""},
}
# Telegram 侧认剧名的门槛：比影库的 0.95 松一点（频道正文常写简称/带表情），
# 但低于这个值就别把别的剧绑进来
TG_BIND_SCORE = 0.86
# 两侧共用的字段（切侧时不跟着清空）：match 是「剧名匹配方式」，两边都要用
_SHARED_SIDE_FIELDS = frozenset({"match"})


def side_of(item: dict) -> str:
    """条目现在用的是哪一侧。"""
    return "telegram" if item.get("kind") == "telegram" else "catalog"


def other_side(side: str) -> str:
    return "telegram" if side == "catalog" else "catalog"


def _alt_slot(item: dict) -> dict:
    alt = item.get("alt")
    if not isinstance(alt, dict):
        alt = item["alt"] = {}
    return alt


def alt_of(item: dict, side: str) -> dict:
    row = _alt_slot(item).get(side)
    return row if isinstance(row, dict) else {}


def side_ready(item: dict, side: str) -> bool:
    """这一侧有没有「能去查」的身份。

    正在用的那一侧一定算就绪（它就是条目的本来身份，有问题让它自己的检查去报错）；
    另一侧的身份在 item["alt"] 里，得先绑上：影库要有剧集页地址，
    Telegram 要有频道（频道留空=不限频道，那不算「已经认出这部剧」）。
    """
    if side_of(item) == side:
        return True
    row = alt_of(item, side)
    if side == "telegram":
        return (bool(str(item.get("telegram_chat") or "").strip())
                or bool(item.get("telegram_chats"))
                or bool(str(row.get("telegram_chat") or "").strip())
                or bool(row.get("telegram_chats"))
                or bool(row.get("unlimited")))
    return bool(str(item.get("url") or "").strip() or str(row.get("url") or "").strip())


def stash_side(item: dict, side: str) -> None:
    """把当前这一侧的身份写进 item["alt"][side]（不动 item 本体）。"""
    row = {k: item.get(k) for k in SIDE_FIELDS[side]}
    if side == "telegram":
        # 「频道留空＝不限频道」也是合法身份：切走再切回来时要认得出来，
        # 否则这种条目一旦切到影库侧就再也回不去 Telegram
        row["unlimited"] = not (str(item.get("telegram_chat") or "").strip()
                                or item.get("telegram_chats"))
    _alt_slot(item)[side] = row


def activate_side(item: dict, side: str) -> bool:
    """把条目切到 side：正在用的一侧收进 alt，side 的身份从 alt 取回。

    返回是否真的换了侧。只在 side 已绑好身份时才有意义（调用方先判 side_ready）；
    切来切去是无损的——`last_message_id` / `sources` 这些会跟着各自那一侧走，
    所以来回换不会让 Telegram 基线归零、也不会丢掉影库的候选源。
    """
    cur = side_of(item)
    stash_side(item, cur)
    if cur == side:
        return False
    load = {**SIDE_BLANK[side], **alt_of(item, side)}
    for key in SIDE_FIELDS[side]:
        item[key] = load.get(key)
    # 另一侧专有的字段要清干净：切到 Telegram 后条目上不该还挂着影库链接，
    # 否则检查缓存键、候选源刷新这些都会拿着过期的对面身份干活（match 两侧共用，不清）
    other = other_side(side)
    for key in SIDE_FIELDS[other]:
        if key in SIDE_FIELDS[side] or key in _SHARED_SIDE_FIELDS:
            continue
        item[key] = SIDE_BLANK[other].get(key)
    item["kind"] = "telegram" if side == "telegram" else "youzi"
    item["side_used_at"] = now_text()
    return True


def _alt_lookup_due(item: dict, side: str, cfg: Optional[dict]) -> bool:
    """这一侧隔了够久没找过才允许再找（找不到就每轮都搜一遍，成本受不了）。"""
    try:
        hours = float((cfg or {}).get("settings", {}).get("alt_lookup_hours", 12) or 0)
    except (TypeError, ValueError):
        hours = 12.0
    if hours <= 0:
        return True
    seen = item.get("alt_lookup")
    last = float((seen or {}).get(side) or 0) if isinstance(seen, dict) else 0.0
    return (time.time() - last) >= hours * 3600


def _mark_alt_lookup(item: dict, side: str) -> None:
    seen = item.get("alt_lookup")
    if not isinstance(seen, dict):
        seen = item["alt_lookup"] = {}
    seen[side] = time.time()


def discover_side(item: dict, side: str, cfg: dict,
                  log: Optional[Callable] = None) -> bool:
    """给条目补上另一侧的身份：同一部剧在影库叫什么、在 Telegram 哪个频道。

    只在「要用这一侧了却还没身份」时找一次，找到记进 alt；找不到返回 False，
    过 `settings.alt_lookup_hours` 小时再试。只收季号对得上、集数认得出的候选，
    绝不自动加入频道（Telegram 侧只记频道引用）。
    """
    say = log or (lambda _m: None)
    _mark_alt_lookup(item, side)
    orig = str(item.get("name") or "")
    name = str(strip_season(orig) or orig).strip()
    if not name:
        return False
    want_season = int(item.get("season") or 0)
    # 条目的 season 字段可能是空的（老数据、手工加的），这时按名字里的「第二季」算；
    # 都没有就是第 1 季。认对面时两侧必须同季（v1.15.18）。
    want_eff = want_season or season_from_name(orig) or 1

    if side == "catalog":
        try:
            catalog = juhe_catalog()
        except Exception:            # noqa: BLE001 - 影库不可用就当没找到
            return False
        best: Optional[dict] = None
        for query in match_queries(name):
            try:
                pages = catalog.search_all(query)
            except Exception:        # noqa: BLE001
                continue
            for source, page, error in pages:
                if error:
                    continue
                for section in page.sections:
                    for entry in section.items:
                        if score_title(name, entry.title) < 0.95:
                            continue
                        # 同一部剧的别的版本（「2018版」对「2048版」、第二季对第一季）不许绑：
                        # 自动认对面没人复核，认错就是把别人的片子合进他的成片
                        if not same_edition(orig, entry.title, want_eff, want_eff):
                            continue
                        # 「X番外」不许认成「X」：分卷词两侧必须一致（v1.15.18）
                        if part_markers(orig) != part_markers(entry.title):
                            continue
                        url = normalize_series_url(entry.url)
                        if not url:
                            continue
                        try:
                            detail = _cached_detail(catalog, source.id, url)
                        except Exception:      # noqa: BLE001
                            continue
                        season, season_name, episodes = _episodes_of(detail, want_eff)
                        if season is None or not episodes:
                            continue
                        if not _season_ok(season_name, want_eff):
                            continue
                        cand = {
                            "source_id": source.id, "url": url,
                            "source_title": entry.title, "sources": [], "sources_at": "",
                            "latest": episodes[-1].index, "at": now_text(),
                        }
                        if best is None or cand["latest"] > int(best.get("latest") or 0):
                            best = cand
            if best is not None:
                break
        if not best:
            say(f"  影库里没找到「{name}」的同剧页")
            return False
        _alt_slot(item)["catalog"] = best
        say(f"  影库侧认出来了：{SRC_LABELS.get(best['source_id'], best['source_id'])}"
            f"「{best['source_title']}」到第 {best['latest']} 集")
        return True

    # Telegram 侧：走统一搜索（频道留空=不限频道，会把多个频道按集并成一条）
    if not tgsearch_exe(cfg).exists():
        say("  没找到频道搜索工具，跳过 Telegram 侧的认剧")
        return False
    try:
        cands = _tg_search_candidates("", name, cfg, say, max_candidates=3)
    except Exception as exc:         # noqa: BLE001
        say(f"  在 Telegram 里搜不了：{exc}")
        return False
    for cand in cands:
        if float(cand.get("score") or 0) < TG_BIND_SCORE:
            continue
        cand_title = str(cand.get("title") or "")
        if not _tg_season_ok(cand_title, want_eff):
            continue
        # 同上：认错版本比不认更糟（「…黄果版」和正版在频道里长得几乎一样）。
        # v1.15.18 起季号按对面标题自己的写着算——频道里没写季号的条目名往往就是基础剧，
        # 「X第二季」认上它会拿第一季的集数去补第二季（实测 10 条）。
        if not side_edition_ok(orig, cand_title, want_eff):
            continue
        latest = int(cand.get("latest") or 0)
        if latest <= 0:
            continue
        chats = [c for c in (cand.get("chats") or []) if isinstance(c, dict) and c.get("chat")]
        if chats and not str(cand.get("chat") or "").strip():
            row = {"telegram_chat": "", "telegram_chats": [
                {"chat": normalize_chat_ref(str(c["chat"])),
                 "chat_id": int(c.get("chat_id") or 0),
                 "title": str(c.get("title") or c["chat"])} for c in chats],
                "tg_chat_id": None}
        else:
            ref = normalize_chat_ref(str(cand.get("chat") or ""))
            if not ref:
                continue
            row = {"telegram_chat": ref, "telegram_chats": [],
                   "tg_chat_id": int(cand.get("chat_id") or 0) or None}
        row.update({"last_message_id": 0, "match": "", "latest": latest,
                    "title": str(cand.get("title") or ""), "at": now_text()})
        _alt_slot(item)["telegram"] = row
        say(f"  Telegram 侧认出来了：{row.get('title') or name}"
            f"（{cand.get('chat_title') or '已追频道'}）到第 {latest} 集")
        return True
    say(f"  Telegram 里没找到「{name}」的同剧")
    return False


def side_signal(check: "CheckResult", side: str, have: int) -> dict:
    """这一侧给到的两个数：最新到第几集、本地下一集在这一侧有没有（能不能下）。"""
    latest = int(getattr(check, "latest", 0) or 0)
    want = int(have or 0) + 1
    nxt = False
    if side == "catalog":
        for ep in (getattr(check, "episodes", None) or []):
            if int(getattr(ep, "index", 0) or 0) == want:
                nxt = not bool(getattr(ep, "locked", False))
                break
    elif want in {int(m.get("ep") or 0) for m in (getattr(check, "new_messages", None) or [])}:
        # Telegram 的 new_messages 是「本地之后」那一批，里面有第 want 集就能接着补
        nxt = True
    return {"side": side, "latest": latest, "next": nxt}


def pick_newest(cands: list, prefer: str) -> dict:
    """两侧里挑一个用。

    先看「本地下一集谁真的有」——latest 再大，缺了本地那一集也补不动，用它会一直停在
    缺口前（那才是真的假最新）；都有或都没有才比最新集数；全平沿用上次那侧，避免来回切。
    """
    return sorted(cands, key=lambda c: (
        0 if c.get("next") else 1,
        -int(c.get("latest") or 0),
        0 if c.get("side") == prefer else 1,
    ))[0]


def check_side(item: dict, side: str, cfg: dict, log: Callable,
               progress: Optional[Callable] = None) -> CheckResult:
    """查某一侧（没身份就先找一次，再切过去）。返回这一侧的检查结果。"""
    label = SIDE_LABELS.get(side, side)
    if side_of(item) != side:
        if not side_ready(item, side):
            log(f"  {label} 侧还没有这部剧的地址，先找一次…")
            if not discover_side(item, side, cfg, log):
                return CheckResult(error=f"{label} 侧没有这部剧的可追地址")
        activate_side(item, side)
    if side == "telegram":
        return _tg_check_cached(item, cfg, log, progress)
    return check_catalog(item, cfg, log)


def _race_enabled(cfg: dict) -> bool:
    return bool((cfg.get("settings") or {}).get("source_race", True))


# 每轮「顺带认对面」的名额（v1.15.16）。None = 没进轮次（单测/单条调用），
# 就按老口径只在本侧补不动时才认；进轮次后由 run_all 开头按设置充上额度。
_RACE_PROBE: dict = {"left": None}


def race_probe_reset(cfg: dict) -> int:
    """一轮开始时给「顺带认对面」充额度，返回本轮额度（0 = 关）。"""
    try:
        left = int((cfg.get("settings") or {}).get("alt_lookup_per_run", 3) or 0)
    except (TypeError, ValueError):
        left = 3
    _RACE_PROBE["left"] = max(0, left)
    return _RACE_PROBE["left"]


def race_probe_take() -> bool:
    """本轮还剩名额就扣一个，返回是否扣到（None = 不在轮次里，不扣）。"""
    left = _RACE_PROBE.get("left")
    if left is None:
        return False
    if left <= 0:
        return False
    _RACE_PROBE["left"] = left - 1
    return True


def race_sides(item: dict, cfg: dict, log: Callable, have: int,
               check: "CheckResult", side: str) -> Optional[dict]:
    """双侧比数：把另一侧也查一次，谁更能补就用谁。不改判断就返回 None。

    成本控制：另一侧还没绑身份时，只有「本侧这次补不动」才去搜一次同剧；
    本侧有得补就先补，认对面那一步留给没新集的那一轮（Telegram 全局搜一次几秒）。
    """
    side = "telegram" if side == "telegram" else "catalog"     # 也接受条目 kind 写法
    other = other_side(side)
    if not side_ready(item, other):
        mine_next = side_signal(check, side, have)["next"]
        if not _alt_lookup_due(item, other, cfg):
            return None
        if mine_next:
            # 本侧还有得补：不白花一次搜索，只在「本轮还留着顺带认对面的名额」时才多查一侧。
            # 存量老条目当年只绑了固定一侧，光靠「本侧补不动才认」永远轮不到它（影库慢慢更也一直有得补），
            # 所以每轮给几个名额，让它们逐步长齐对面身份（v1.15.16）。
            if not race_probe_take():
                return None
            log(f"  顺带认一次 {SIDE_LABELS[other]}：看看同一部在那边有没有更新的…")
        else:
            log(f"  本侧这次补不动，去 {SIDE_LABELS[other]} 找同一部有没有更新的…")
        if not discover_side(item, other, cfg, log):
            return None
    alt_check = check_side(item, other, cfg, log, None)
    if getattr(alt_check, "error", "") or not int(getattr(alt_check, "latest", 0) or 0):
        activate_side(item, side)          # 另一侧读不出来，切回去按本侧走
        log(f"  {SIDE_LABELS[other]} 这轮读不出集数"
            f"（{getattr(alt_check, 'error', '') or '没认出集数'}），仍用{SIDE_LABELS[side]}")
        return None
    mine = side_signal(check, side, have)
    theirs = side_signal(alt_check, other, have)
    win = pick_newest([mine, theirs], prefer=side)
    item["source_race"] = {
        "at": now_text(), "have": int(have or 0), "used": win["side"],
        "sides": {c["side"]: {"latest": c["latest"], "next": bool(c["next"])}
                  for c in (mine, theirs)},
    }
    why = (f"{SIDE_LABELS[side]} 到第 {mine['latest']} 集、"
           f"{SIDE_LABELS[other]} 到第 {theirs['latest']} 集")
    if win["side"] == side:
        activate_side(item, side)
        item["source_race"]["why"] = f"{why}，仍用{SIDE_LABELS[side]}"
        log(f"  双侧比数：{why}，仍用{SIDE_LABELS[side]}")
        return {"side": side, "check": check}
    gap = ""
    if win["next"] and not mine["next"]:
        gap = f"（第 {int(have or 0) + 1} 集只有 {SIDE_LABELS[other]} 有）"
    item["source_race"]["why"] = f"{why}，改用{SIDE_LABELS[other]}{gap}"
    log(f"  双侧比数：{why}，改用{SIDE_LABELS[other]}{gap}")
    return {"side": other, "check": alt_check}


def race_line(item: dict) -> str:
    """双侧比数的一句话快照（两边各到第几集、这次用了谁）。没比过返回空串。"""
    row = item.get("source_race")
    if not isinstance(row, dict) or not row:
        return ""
    sides = row.get("sides") or {}
    cat = sides.get("catalog") or {}
    tg = sides.get("telegram") or {}
    parts = []
    if cat:
        parts.append(f"影库 第 {int(cat.get('latest') or 0)} 集")
    if tg:
        parts.append(f"Telegram 第 {int(tg.get('latest') or 0)} 集")
    if not parts:
        return ""
    head = "双侧比数：" + " · ".join(parts)
    used = SIDE_LABELS.get(str(row.get("used") or ""), "")
    if used:
        head += f" → 用 {used}"
    when = str(row.get("at") or "")
    if when:
        head += f"（{when}）"
    why = str(row.get("why") or "")
    return head + (f"\n{why}" if why else "")


def bind_alt_batch(cfg: dict, log: Optional[Callable] = None, side: str = "",
                   apply: bool = False, limit: int = 0, force: bool = False,
                   sleep_s: float = 1.0,
                   report_dir: Optional[Path] = None) -> dict:
    """给存量条目补绑「另一侧」身份（v1.15.16）。

    老条目当年只绑了一侧（影库链接或 Telegram 频道），双侧比数里另一侧永远是空的。
    这里顺着清单一条条去对面认：影库侧按剧名搜同剧页、Telegram 侧全局搜频道组，
    两道闸门不变（同版 `same_edition` + 季号 + 相似度），认不到就记一笔退避。

    默认**只预览**：真去搜、只写报告，绝不改 `watchlist.json`。
    `apply=True` 才落盘——先备份清单，再在配置锁内只合并 `alt` / `alt_lookup` 两个键，
    别的字段（集数、链接、频道、结果）一个都不碰，回滚就是还原备份。
    """
    say = log or (lambda _m: None)
    items = [i for i in (cfg.get("items") or []) if isinstance(i, dict) and i.get("id")]
    total = len(items)
    want = side if side in SIDES else ""
    rows: list[dict] = []
    attempts = 0
    hit = 0
    skipped = {"already": 0, "backoff": 0, "noname": 0}
    t_start = time.time()
    spent = 0.0

    say(f"补绑对面的身份：清单 {total} 条，{'落盘' if apply else '只预览（不写清单）'}"
        f"{f'，最多试 {limit} 条' if limit else ''}")

    for pos, item in enumerate(items, 1):
        target = want or other_side(side_of(item))
        row = {
            "id": str(item.get("id")), "name": str(item.get("name") or ""),
            "kind": str(item.get("kind") or ""), "have": int(item.get("have_upto") or 0),
            "target": target, "ok": False, "skip": "", "reason": "",
            "latest": 0, "title": "", "where": "", "sec": 0.0,
        }
        if not row["name"].strip():
            row["skip"] = "noname"
            skipped["noname"] += 1
            rows.append(row)
            continue
        if not force and side_ready(item, target):
            row["skip"] = "already"
            skipped["already"] += 1
            rows.append(row)
            continue
        if not force and not _alt_lookup_due(item, target, cfg):
            row["skip"] = "backoff"
            skipped["backoff"] += 1
            rows.append(row)
            continue

        attempts += 1
        lines: list[str] = []

        def note(msg: str, _lines=lines) -> None:
            text = str(msg).rstrip()
            if text:
                _lines.append(text.strip())
            say(msg)

        say("")
        say(f"【{pos}/{total}】{row['name']}（本地第 {row['have']} 集）"
            f"→ 去 {SIDE_LABELS.get(target, target)} 认一次")
        t0 = time.time()
        try:
            ok = discover_side(item, target, cfg, note)
        except Exception as exc:               # noqa: BLE001 - 单条失败不影响别的
            ok = False
            row["reason"] = f"{type(exc).__name__}: {exc}"
            say(f"  ✗ 认对面出错：{row['reason']}")
        row["sec"] = round(time.time() - t0, 1)
        spent += row["sec"]
        row["ok"] = bool(ok)
        if ok:
            hit += 1
            alt = alt_of(item, target)
            row["latest"] = int(alt.get("latest") or 0)
            row["title"] = str(alt.get("title") or alt.get("source_title") or "")
            if target == "telegram":
                chats = alt.get("telegram_chats") or []
                row["where"] = (f"{len(chats)} 个频道合并" if chats
                                else str(alt.get("telegram_chat") or ""))
            else:
                row["where"] = str(alt.get("url") or "")
        elif not row["reason"]:
            row["reason"] = lines[-1] if lines else "没找到"
        rows.append(row)

        if limit and attempts >= limit:
            say(f"  到上限 {limit} 条，先停（下次再接着认剩下的）")
            for rest in items[pos:]:
                rows.append({
                    "id": str(rest.get("id")), "name": str(rest.get("name") or ""),
                    "kind": str(rest.get("kind") or ""),
                    "have": int(rest.get("have_upto") or 0),
                    "target": other_side(side_of(rest)) if not want else want,
                    "ok": False, "skip": "notreached", "reason": "", "latest": 0,
                    "title": "", "where": "", "sec": 0.0,
                })
            break
        if sleep_s > 0 and pos < total:
            time.sleep(sleep_s)

    rate = (spent / attempts) if attempts else 0.0
    decided = [r for r in rows if not r["skip"]]
    left = max(0, total - skipped["already"] - skipped["noname"])
    summary = {
        "at": now_text(), "items": total, "attempted": attempts, "hit": hit,
        "already": skipped["already"], "backoff": skipped["backoff"],
        "noname": skipped["noname"], "sec": round(spent, 1),
        "avg_sec": round(rate, 1),
        "eta_minutes": round(rate * max(0, left - attempts) / 60, 1),
        "apply": bool(apply), "rows": rows,
    }

    # ---- 报告（预览也写，方便复核；落在数据目录下，不进仓库） ----
    out_dir = Path(report_dir) if report_dir else TOOL_DIR
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    md_path = out_dir / f"bind-alt-{stamp}.md"
    js_path = out_dir / f"bind-alt-{stamp}.json"
    with contextlib.suppress(OSError):
        out_dir.mkdir(parents=True, exist_ok=True)
        head = [
            f"# 补绑对面身份报告 {summary['at']}",
            "",
            f"- 清单条目 {total} 条；这次去认 {attempts} 条，认出 {hit} 条"
            f"（{('%.0f%%' % (100.0 * hit / attempts)) if attempts else '—'}）",
            f"- 已有对面身份跳过 {skipped['already']} 条；退避中跳过 {skipped['backoff']} 条；"
            f"没有剧名跳过 {skipped['noname']} 条",
            f"- 用时 {summary['sec']} 秒，平均 {summary['avg_sec']} 秒/条；"
            f"剩下约 {left - attempts} 条预计还要 {summary['eta_minutes']} 分钟",
            f"- 模式：{'已写入清单' if apply else '仅预览，未写清单'}",
            "",
            "| # | 条目 | 本地集数 | 对面 | 结果 | 对面到第几集 | 对面是谁 | 秒 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for n, r in enumerate(rows, 1):
            if r["skip"] == "already":
                verdict = "已绑，跳过"
            elif r["skip"] == "backoff":
                verdict = "退避中，跳过"
            elif r["skip"] == "noname":
                verdict = "没有剧名，跳过"
            elif r["skip"] == "notreached":
                verdict = "这次没轮到（下次接着认）"
            else:
                verdict = "认出" if r["ok"] else f"没认出（{r['reason']}）"
            head.append(
                f"| {n} | {r['name'] or r['id']} | {r['have']} | "
                f"{SIDE_LABELS.get(r['target'], r['target'])} | {verdict} | "
                f"{r['latest'] or '—'} | {r['where'] or '—'} | {r['sec'] or '—'} |")
        head += ["", "## 认不出的原因（逐条）", ""]
        misses = [r for r in rows if not r["ok"] and not r["skip"]]
        if not misses:
            head.append("（没有认不出的）")
        for r in misses:
            head.append(f"- {r['name']}：{r['reason']}")
        md_path.write_text("\n".join(head) + "\n", encoding="utf-8")
        write_json(js_path, summary)
    summary["report_md"] = str(md_path)
    summary["report_json"] = str(js_path)

    say("")
    say(f"补绑对面：去认 {attempts} 条，认出 {hit} 条"
        f"（已绑跳过 {skipped['already']}、退避跳过 {skipped['backoff']}、"
        f"没剧名 {skipped['noname']}），用时 {summary['sec']} 秒")
    say(f"报告：{md_path}")

    # ---- 落盘（只有 apply 才走） ----
    if apply and hit:
        backup = out_dir / f"watchlist.backup-bindalt-{stamp}.json"
        wrote = 0
        try:
            if CONFIG_FILE.exists():
                shutil.copy2(CONFIG_FILE, backup)
            disk = load_config()
            by_id = {str(i.get("id")): i for i in (disk.get("items") or [])
                     if isinstance(i, dict)}
            mem_by_id = {str(i.get("id")): i for i in items}
            for r in rows:
                if not r["ok"]:
                    continue
                tgt_item = by_id.get(r["id"])
                src_item = mem_by_id.get(r["id"])
                if not tgt_item or not src_item:
                    continue
                alt = src_item.get("alt")
                if isinstance(alt, dict) and alt:
                    tgt_item["alt"] = copy.deepcopy(alt)
                seen = src_item.get("alt_lookup")
                if isinstance(seen, dict) and seen:
                    tgt_item["alt_lookup"] = copy.deepcopy(seen)
                wrote += 1
            if wrote:
                save_config(disk, keep_disk_settings=True)
        except Exception as exc:               # noqa: BLE001
            summary["apply_error"] = f"{type(exc).__name__}: {exc}"
            say(f"✗ 写清单失败：{summary['apply_error']}（原清单已备份在 {backup}）")
        else:
            summary["wrote"] = wrote
            summary["backup"] = str(backup)
            say(f"已写入清单 {wrote} 条（只合并 alt / alt_lookup）；备份：{backup}")
            with contextlib.suppress(OSError):
                with open(md_path, "a", encoding="utf-8") as fh:
                    fh.write(f"\n已写入清单 {wrote} 条；备份 {backup}\n")
    elif apply:
        say("没有认出任何一条，清单没动。")
    else:
        say("预览模式：清单没动。确认没问题后加 --apply 落盘。")
    return summary


def clear_detail_cache() -> None:
    _DETAIL_CACHE.clear()
    _DETAIL_ERRORS.clear()


def _cached_detail(catalog, source_id: str, url: str, ttl: float = _DETAIL_TTL):
    key = (source_id, url)
    err = _DETAIL_ERRORS.get(key)
    if err:
        raise RuntimeError(err)
    hit = _DETAIL_CACHE.get(key)
    now = time.time()
    if hit and now - hit[0] < ttl:
        return hit[1]
    detail = catalog.detail(source_id, url)
    if len(_DETAIL_CACHE) > 600:
        _DETAIL_CACHE.clear()
    _DETAIL_CACHE[key] = (now, detail)
    return detail


def _juhe_season_episodes(seasons: list, title: str, name: str) -> tuple[object, int]:
    """多季页面该报哪一季的集数：剧名/页内季名写了第 N 季就报那一季，否则报最多的那季。

    「有五个姐姐的我 · 第3季」这种一页装三季的，整页 24 集对加第 3 季的人没有意义；
    和检查时选季同一个口径才不会自相矛盾（检查也是按季取集数）。
    """
    want = season_from_name(name) or season_from_name(title)
    if want:
        for s in seasons:
            if season_from_name(str(getattr(s, "name", "") or "")) == want:
                return s, want
    return max(seasons, key=lambda s: len(s.episodes)), 0


def _juhe_annotate_counts(cands: list[dict], catalog, say: Callable, name: str = "",
                          workers: int = 4) -> None:
    """给聚合影库的候选补上「共几集」，就在结果表里显示出来。

    影库搜索只回标题和链接，集数得读剧集页才知道。每一部多读一次页面即可
    （最多 8 条、4 路并发，1 秒级），读不到就留空——宁可显示「—」，也不编一个集数。
    多季页面报「剧名点明的那一季」的集数，没点明才报最多的一季。
    """
    todo = [c for c in cands
            if str(c.get("kind") or "") == "youzi" and str(c.get("url") or "").strip()]
    if not todo:
        return

    def one(cand: dict) -> tuple[dict, str]:
        try:
            detail = _cached_detail(catalog, str(cand.get("source") or ""),
                                    str(cand.get("url") or ""))
        except Exception as exc:      # noqa: BLE001 - 单个页面读不到不能拖垮整次搜索
            return cand, f"{type(exc).__name__}: {exc}"[:120]
        seasons = [s for s in (detail.seasons or []) if getattr(s, "episodes", None)]
        if not seasons:
            return cand, "剧集页里一集都没解析出来"
        picked, want = _juhe_season_episodes(seasons, str(cand.get("title") or ""), name)
        picks = [int(getattr(e, "index", 0) or 0) for e in picked.episodes]
        latest = max([i for i in picks if i > 0], default=0)
        count = len(picked.episodes)
        if not count:
            return cand, "剧集页里一集都没解析出来"
        cand["episodes"] = count
        cand["latest"] = latest
        cand["seasons"] = len(seasons)
        label = str(cand.get("source_label") or cand.get("source") or "")
        bits = [label]
        if len(seasons) > 1:
            total = sum(len(s.episodes) for s in seasons)
            # 集数一列已经写了这一季的集数，详情列只补充「整页其实几季几集」
            bits.append(f"第 {want} 季，整页 {len(seasons)} 季 {total} 集" if want
                        else f"{len(seasons)} 季，最多的一季 {count} 集")
        if latest and latest != count:
            bits.append(f"到第 {latest} 集")
        cand["detail"] = "｜".join(bits)
        return cand, ""

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        for cand, problem in pool.map(one, todo):
            if problem:
                say(f"    {cand.get('title') or '?'} 的集数没读到：{problem}")


def _sources_stale(item: dict, days: float = 7) -> bool:
    """候选源列表是否需要刷新（没建过、或超过一周没更新）。"""
    if item.get("kind") in ("telegram", "localhttp") or not item.get("url"):
        return False
    raw = str(item.get("sources_at") or "").strip()
    if not raw:
        return True
    try:
        stamp = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    return (datetime.now() - stamp).total_seconds() > days * 86400


def candidates_of(item: dict) -> list[tuple[str, str]]:
    """一个条目的全部候选源（片源, 剧集页），主源排第一，已去重。

    条目本身只有一个主源；`sources` 是自动匹配时存下来的同剧其他源。
    检查时全部读一遍，谁的集数最全就用谁，不把某一条源写死。
    """
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(source_id, url) -> None:
        u = normalize_series_url(url or "")
        sid = source_id_of_url(u) or (source_id or "youzi").strip()
        if not u or (sid, u) in seen:
            return
        seen.add((sid, u))
        out.append((sid, u))

    add(item.get("source_id"), item.get("url"))
    for cand in item.get("sources") or []:
        if isinstance(cand, dict):
            add(cand.get("source_id"), cand.get("url"))
    return out


def series_targets(items: list[dict]) -> list[tuple[str, str]]:
    """清单里所有需要读剧集页的（片源, 地址），含候选源，已去重。"""
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        if item.get("kind") in ("telegram", "localhttp"):
            continue
        for key in candidates_of(item):
            if key in seen:
                continue
            seen.add(key)
            out.append(key)
    return out


def prefetch_details(items: list[dict], log: Optional[Callable] = None,
                     workers: int = 6, board: Optional["ProgressBoard"] = None,
                     on_tick: Optional[Callable] = None) -> dict:
    """并发读剧集页并写进缓存，后面的逐部检查直接命中缓存，不再排队等网络。"""
    targets = series_targets(items)
    if not targets:
        return {"total": 0, "ok": 0, "failed": {}}
    catalog = juhe_catalog()
    total = len(targets)
    done = 0
    failed: dict[tuple[str, str], str] = {}
    lock = threading.Lock()
    t0 = time.time()

    def work(pair: tuple[str, str]):
        sid, url = pair
        try:
            _cached_detail(catalog, sid, url)
        except Exception:  # noqa: BLE001 限流时退避一次再试
            time.sleep(0.8)
            _cached_detail(catalog, sid, url)
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = {pool.submit(work, p): p for p in targets}
        for fut in concurrent.futures.as_completed(futures):
            sid, url = futures[fut]
            with lock:
                done += 1
                try:
                    fut.result()
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc)[:160] or type(exc).__name__
                    failed[(sid, url)] = msg
                    _DETAIL_ERRORS[(sid, url)] = msg
                frac = done / total
                if board is not None:
                    board.prefetch(frac, f"{done}/{total} 个剧集页")
                if on_tick:
                    on_tick(frac, done, total)
    if log:
        log(f"  剧集页预读完成：{total} 个 / {workers} 路并发，用时 {time.time() - t0:.1f}s"
            f"，失败 {len(failed)} 个")
    return {"total": total, "ok": done - len(failed), "failed": failed}


def normalize_series_url(url: str) -> str:
    """把单集链接归一化成剧集页链接（柚子 /dramas/x/ 与野果 /drama/detail/id/ 两种形态）。"""
    url = (url or "").strip()
    if not url:
        return ""
    m = re.match(r"(https?://[^/]+/dramas/[^/]+)/", url)
    if m:
        return m.group(1) + "/"
    m = re.search(r"(https?://[^/]+)/drama/(?:detail|video)/(\d+)", url)
    if m:
        return f"{m.group(1)}/drama/detail/{m.group(2)}/"
    return url


def pick_season(detail, season_no: int):
    if not detail.seasons:
        return None
    if season_no:
        for season in detail.seasons:
            m = re.search(r"(\d+)", season.name or "")
            if m and int(m.group(1)) == season_no:
                return season
    if len(detail.seasons) == 1:
        return detail.seasons[0]
    # 没有精确季号：取集数最多的那一季，避免误用空季
    return max(detail.seasons, key=lambda s: len(s.episodes))


def _season_ok(season_name: str, want: int) -> bool:
    """条目标了第几季时，只认季号写得明明白白的那一季。

    多源场景下这条防的是错季：站内某个源把好几季合成「全部剧集」，
    集数看着最多，但那是第 1 季的内容，绝不能拿去补第 2 季。
    第 1 季的条目允许「全部剧集」这种不分季的页面，但不允许别的季。
    """
    got = season_from_name(season_name or "")
    if want <= 1:
        return got in (0, 1)
    return got == want


def _episodes_of(detail, season_no: int):
    season = pick_season(detail, season_no)
    if season is None:
        return None, None, []
    episodes = [
        EpisodeRef(index=int(ep.index), name=str(ep.name or f"第{ep.index}集"),
                   url=str(ep.url), locked=bool(ep.locked),
                   episode_id=int(getattr(ep, "episode_id", 0) or 0),
                   duration=int(getattr(ep, "duration", 0) or 0))
        for ep in season.episodes if int(ep.index) > 0
    ]
    episodes.sort(key=lambda e: e.index)
    return season, (season.name or ""), episodes


def check_catalog(item: dict, cfg: dict, log: Callable) -> CheckResult:
    """读这个条目的全部候选源，取集数最全的那一个。

    只要最新：主源停更、别的源还在更新时自动用别的源，不把某一源写死。
    集数一样时优先沿用上次的源，避免每天来回切。
    """
    fixed = fix_item_source(item)
    if fixed:
        log(f"  链接是 {SRC_LABELS.get(fixed, fixed)} 的，来源已改为 {SRC_LABELS.get(fixed, fixed)}")
    cands = candidates_of(item)
    if not cands:
        return CheckResult(error="还没填剧集页链接")
    # 刚查过就用上次结果：只检查完紧接着追更时，不必把整份清单重新查一遍
    hit = cached_check_result(item, cfg)
    if hit is not None:
        hit.note = f"{hit.note}（复用刚查过的结果）"
        log(f"  刚查过，直接用上次结果：最新第 {hit.latest} 集")
        return hit
    source_id = (item.get("source_id") or "youzi").strip()
    season_no = int(item.get("season") or 0)
    try:
        catalog = juhe_catalog()
    except Exception as exc:  # noqa: BLE001
        return CheckResult(error=f"读取剧集页失败：{exc}")

    good: list[dict] = []
    problems: list[str] = []
    season_warn = ""
    primary_key = (source_id, normalize_series_url(item.get("url") or ""))
    for sid, url in cands:
        is_primary = (sid, url) == primary_key
        try:
            detail = _cached_detail(catalog, sid, url)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{SRC_LABELS.get(sid, sid)} 读取失败")
            if len(cands) == 1:
                return CheckResult(error=f"读取剧集页失败：{exc}")
            continue
        season, season_name, episodes = _episodes_of(detail, season_no)
        if season is None or not episodes:
            problems.append(f"{SRC_LABELS.get(sid, sid)} 没有解析到集数")
            continue
        if not _season_ok(season_name, season_no):
            # 季号对不上就不参与比集数：站内「全部剧集」常是另一季，
            # 拿它补第 N 季会把整季内容合错，宁可报错让人核对。
            problems.append(
                f"{SRC_LABELS.get(sid, sid)} 的季名「{season_name}」对不上第 {season_no} 季")
            continue
        good.append({
            "sid": sid, "url": url, "season": season_name, "episodes": episodes,
            "latest": episodes[-1].index,
            "name": (detail.source_name or SRC_LABELS.get(sid, sid)),
            "title": detail.title or item["name"],
        })
    if not good:
        return CheckResult(error="；".join(problems) or "所有候选源都读不到")

    # 集数最多的排前面；一样多时沿用原来那个源
    good.sort(key=lambda g: (-g["latest"], 0 if g["sid"] == source_id else 1))
    best = good[0]
    others = [{"source_id": g["sid"], "source_name": g["name"],
               "latest": g["latest"], "title": g["title"]} for g in good[1:]]

    note = (f"[{best['name']}] {best['season']} 共 {len(best['episodes'])} 集，"
            f"最新第 {best['latest']} 集")
    if others:
        tail = "，".join(f"{o['source_name']}第 {o['latest']} 集" for o in others)
        note += f"（其他源：{tail}）"
    if problems:
        note += "（" + "；".join(problems) + "）"
    unlocked = [e for e in best["episodes"] if not e.locked]
    if len(unlocked) < len(best["episodes"]):
        note += f"（其中 {len(best['episodes']) - len(unlocked)} 集需要解锁）"
    result = CheckResult(latest=best["latest"], episodes=best["episodes"],
                         title=best["title"], note=note,
                         source_id=best["sid"], source_url=best["url"],
                         source_title=best["title"], others=others)
    save_check_result(item, result)
    return result


# 兼容旧名
check_youzi = check_catalog


def refresh_sources(item: dict, cfg: dict, log: Optional[Callable] = None) -> list[dict]:
    """按剧名搜全部已启用源，把同一部剧的其他源记进 item["sources"]，不动主源。

    只收「基名和版本标记都对得上」的候选（相似度 ≥0.95），
    站内只写基名的那种（0.90）不收，免得把另一版当成同一部去取最新。
    """
    name = strip_season(item.get("name") or "") or item.get("name") or ""
    if not name or item.get("kind") == "telegram" or not item.get("url"):
        return []
    try:
        catalog = juhe_catalog()
    except Exception:  # noqa: BLE001
        return []
    main = ((item.get("source_id") or "youzi").strip(),
            normalize_series_url(item.get("url") or ""))
    want_season = int(item.get("season") or 0)
    found: dict[tuple[str, str], dict] = {}
    seen_titles: set[tuple[str, str]] = set()
    for query in match_queries(name):
        try:
            pages = catalog.search_all(query)
        except Exception:  # noqa: BLE001
            continue
        for source, page, error in pages:
            if error:
                continue
            for section in page.sections:
                for entry in section.items:
                    if score_title(name, entry.title) < 0.95:
                        continue
                    url = normalize_series_url(entry.url)
                    if not url or (source.id, url) == main:
                        continue
                    # 同一个源的同名页面只留一个（搜索页常把同一部列两遍）
                    title_key = (source.id, entry.title)
                    if title_key in seen_titles:
                        continue
                    # 季号对不上就别收：站内「全部剧集」那种，集数最多但可能是别的季
                    try:
                        det = _cached_detail(catalog, source.id, url)
                    except Exception:  # noqa: BLE001
                        continue
                    _s, sname, eps = _episodes_of(det, want_season)
                    if not _s or not eps or not _season_ok(sname, want_season):
                        continue
                    seen_titles.add(title_key)
                    found.setdefault((source.id, url), {
                        "source_id": source.id,
                        "source_name": source.name or SRC_LABELS.get(source.id, source.id),
                        "url": url,
                        "title": entry.title,
                    })
        if found:
            break
    item["sources"] = list(found.values())
    item["sources_at"] = now_text()
    if log and found:
        names = "、".join(v["source_name"] for v in found.values())
        log(f"    另有同剧源：{names}")
    return item["sources"]


def _scaled_progress(progress, lo: float, hi: float):
    """把子阶段自己的 0–1 映射到本条目的 lo–hi 区间，让进度条单调往前走。"""
    if progress is None:
        return None

    def cb(fraction: float, text: str) -> None:
        value = lo + (hi - lo) * max(0.0, min(1.0, float(fraction or 0)))
        progress(value, text)

    return cb


DEFAULT_EPISODE_PARALLEL = 3
EPISODE_PARALLEL_MAX = 8


def episode_parallel(cfg: dict) -> int:
    """同时下载几集（`settings.episode_parallel`，设置页「单剧下载并发」）。

    以前这个位置是 1：一集接一集地下，一集内部虽然开了 8 个分片线程，但一部
    20 集的剧就是 20 个来回，墙上时间几乎等于逐集相加。改成多集并行后，同一
    部剧的几集同时下，瓶颈才回到带宽上。
    """
    try:
        n = int((cfg.get("settings") or {}).get("episode_parallel") or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        n = DEFAULT_EPISODE_PARALLEL
    return max(1, min(EPISODE_PARALLEL_MAX, n))


def segment_jobs(cfg: dict, parallel: int = 1) -> int:
    """一集内部同时拉几个分片（`settings.episode_jobs`，老设置项，语义不变）。

    多集并行时按集数均分，让**总连接数**大致仍等于用户原来的设定——
    否则 3 集并行 × 8 分片 = 24 条连接打同一个站，很容易换来 429。
    """
    try:
        n = int((cfg.get("settings") or {}).get("episode_jobs") or 8)
    except (TypeError, ValueError):
        n = 8
    n = max(1, min(32, n))
    if parallel > 1:
        n = max(2, n // max(1, parallel))
    return n


def _download_episodes(item: dict, targets: list[EpisodeRef], cfg: dict,
                       log: Callable, progress: Optional[Callable],
                       worker: Callable[[EpisodeRef, Callable], Path],
                       label: str = "下载") -> list[Path]:
    """按集并行跑 `worker(ep, tick)`，返回按集数排序的落盘路径。

    - `worker` 自己判断这一集是不是已经在素材目录里（已存在就直接 tick(1.0)）；
    - 进度 = 各集进度之和 / 集数，每一集自己的进度只增不减，所以总进度单调；
    - **一集失败不连坐**：其余集继续跑完（已下好的文件留在磁盘上，下次直接复用），
      最后才抛第一条错误。原来的写法是第 3 集失败就整批中断，第 4、5 集白等。
    - 只有一条集数或并行度=1 时走串行，行为和改造前一致（细粒度百分比也保留）。
    """
    targets = [ep for ep in (targets or [])]
    if not targets:
        return []
    total = len(targets)
    parallel = min(total, episode_parallel(cfg))
    lock = threading.Lock()
    frac: dict[int, float] = {int(ep.index): 0.0 for ep in targets}
    detail: dict[int, str] = {}
    finished: list[int] = []
    paths: dict[int, Path] = {}
    errors: list[tuple[int, Exception]] = []
    last_report = [0.0]

    def report(idx: int, value: float, text: str = "", force: bool = False) -> None:
        if progress is None:
            return
        with lock:
            frac[idx] = max(frac[idx], max(0.0, min(1.0, float(value))))
            if text:
                detail[idx] = text
            done_count = len(finished)
            shown = detail.get(idx) or f"第 {idx} 集"
            now = time.time()
            if not force and now - last_report[0] < 0.15:
                return
            last_report[0] = now
            value_total = sum(frac.values()) / total
        progress(min(0.999, max(0.0, value_total)),
                 f"{label} {done_count}/{total} 集：{shown}")

    def run_one(ep: EpisodeRef) -> None:
        idx = int(ep.index)

        def tick(value: float, text: str = "") -> None:
            report(idx, value, text)

        try:
            path = worker(ep, tick)
        except Exception as exc:  # noqa: BLE001 —— 单集失败不该毁掉整批
            with lock:
                errors.append((idx, exc))
            log(f"  ✗ 第 {idx} 集没成：{exc}")
            return
        if not path:
            with lock:
                errors.append((idx, RuntimeError(f"第 {idx} 集下载后没有生成文件")))
            log(f"  ✗ 第 {idx} 集下载后没有生成文件")
            return
        with lock:
            paths[idx] = Path(path)
            finished.append(idx)
            frac[idx] = 1.0
        report(idx, 1.0, f"第 {idx} 集完成", force=True)

    if parallel <= 1:
        for ep in targets:
            run_one(ep)
    else:
        log(f"  多集并行：{parallel} 路同时下载（单剧下载并发 = {parallel}，"
            f"每集分片 {segment_jobs(cfg, parallel)} 路）")
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=parallel, thread_name_prefix="epdl") as pool:
            list(pool.map(run_one, targets))
    if errors:
        errors.sort(key=lambda pair: pair[0])
        raise errors[0][1]
    return [paths[int(ep.index)] for ep in sorted(targets, key=lambda ep: int(ep.index))]


def download_youzi(item: dict, targets: list[EpisodeRef], cfg: dict,
                   log: Callable, progress: Optional[Callable] = None) -> list[Path]:
    if str(JUHE_DIR) not in sys.path:
        sys.path.insert(0, str(JUHE_DIR))
    import youzi_dl  # noqa: PLC0415

    settings = cfg["settings"]
    material_dir = Path(item.get("material_dir") or settings["material_dir"])
    material_dir.mkdir(parents=True, exist_ok=True)
    name = safe_name(item["name"])
    quality = str(settings.get("quality") or "")
    parallel = min(max(1, len(targets)), episode_parallel(cfg))
    jobs = segment_jobs(cfg, parallel)
    floor = int(settings.get("min_download_bytes") or 1024 * 1024)

    youzi_dl.logger = lambda msg="": log("  " + str(msg)) if str(msg).strip() else None
    # 分片进度默认直接写 sys.stdout：pythonw 下 stdout 是 None，会让下载线程直接报错。
    # 所以无论并行与否，progress_hook 都必须装一个。
    # 它是**模块级全局**且回调不带集号：多集并行时根本分不清这次回调属于哪一集，
    # 硬接上去只会让进度条来回跳，因此并行时挂空钩子、进度按"已完成集数"走。
    youzi_dl.stop_event.clear()
    if parallel > 1:
        youzi_dl.progress_hook = lambda *a, **k: None

    # 每个下载线程用自己的 Http：CookieJar/opener 不是线程安全的，共用一份会丢 cookie
    # （站点直接 403）。线程内登录一次，后面这一集的所有分片复用。
    tls = threading.local()

    def http_of_thread():
        http = getattr(tls, "http", None)
        if http is None:
            http = youzi_dl.Http(retries=4)
            with contextlib.suppress(Exception):
                youzi_dl.bootstrap_account(http)
            tls.http = http
        return http

    def worker(ep: EpisodeRef, tick: Callable) -> Path:
        target = material_dir / f"{name}-{ep.index}.mp4"
        if target.exists() and target.stat().st_size > 1024 * 1024:
            log(f"  第 {ep.index} 集已在素材目录，跳过下载")
            tick(1.0, f"第 {ep.index} 集已存在")
            return target
        if parallel <= 1:
            # 单路时全局钩子就是给这一集用的，可以把分片百分比直接送到界面
            last_pct = [-1]

            def on_part(done, count, bytes_done, speed, eta, pct, _ep=ep):
                bucket = int(pct)
                if bucket == last_pct[0] and bucket < 100:
                    return
                last_pct[0] = bucket
                tick(0.03 + 0.94 * (pct / 100.0),
                     f"第 {_ep.index} 集 {pct:.0f}%  "
                     f"{human_size(bytes_done)}  {human_size(speed)}/s")

            youzi_dl.progress_hook = on_part
        log(f"  下载第 {ep.index} 集…")
        tick(0.03, f"第 {ep.index} 集解析地址")
        try:
            produced = youzi_dl.download_episode(
                http_of_thread(), ep.url, str(material_dir), quality, jobs,
                keep_parts=False, force=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"第 {ep.index} 集下载失败：{exc}") from exc
        if not produced or not Path(produced).exists():
            raise RuntimeError(f"第 {ep.index} 集下载后没有生成文件")
        produced_path = Path(produced)
        if produced_path != target:
            _move_into_place(produced_path, target)
        # P5 / T5.1：不再只看"大于 1MB"，而是走通用校验（存在/非零/可读/时长）。
        # 半截文件常常也超过 1MB，只有读不出时长或尾部读不到才算真失败。
        check = _verify_output_file(target, cfg, log, require_duration=True, min_bytes=floor)
        if not check.get("ok"):
            raise RuntimeError(f"第 {ep.index} 集校验未通过：{check.get('detail') or check.get('status')}")
        size = target.stat().st_size
        _mark_material(target, item, "youzi")
        log(f"  第 {ep.index} 集完成：{target.name}（{human_size(size)}）")
        return target

    return _download_episodes(item, targets, cfg, log, progress, worker, label="下载")


# --------------------------------------------------------------------------
# 通用下载：任何片源都能用（柚子以外的源走这里）
# --------------------------------------------------------------------------
_RETRY_STATUS = {403, 408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524}


def _http_get(url: str, headers: dict, tries: int = 4, timeout=(15, 45)):
    import requests  # noqa: PLC0415

    last: Optional[Exception] = None
    for attempt in range(tries):
        resp = None
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            if resp.status_code in _RETRY_STATUS:
                status = resp.status_code
                resp.close()
                raise RuntimeError(f"HTTP {status}")
            resp.raise_for_status()
            return resp
        except Exception as exc:  # noqa: BLE001
            last = exc
            if resp is not None:
                with contextlib.suppress(Exception):
                    resp.close()
            if attempt + 1 >= tries:
                break
            time.sleep(min(4.0, 0.6 * (2 ** attempt)))
    raise RuntimeError(f"网络请求失败：{str(last)[:90]}")


def _http_bytes(url: str, headers: dict) -> bytes:
    with _http_get(url, headers) as resp:
        return resp.content


def _http_text(url: str, headers: dict) -> str:
    with _http_get(url, headers) as resp:
        if not resp.encoding:
            resp.encoding = "utf-8"
        return resp.text


def _unpad_aes(data: bytes) -> bytes:
    """TS 分片按 16 字节整块加密，末尾 padding 需去掉（一般是 PKCS#7）。"""
    if len(data) < 16:
        return data
    n = data[-1]
    if 1 <= n <= 16 and len(data) % 16 == 0:
        return data[:-n]
    return data[: len(data) - (len(data) % 16)]


SEG_CACHE_DIR = "segs"


def seg_cache_dir(cache_key: str, identity: dict) -> Path:
    """分片缓存目录：`segs/<剧名-集数>-<身份指纹 8 位>`。

    指纹由「哪个片源 + 哪一集 + 分片总数」决定，不含会过期的 URL 和 token。
    """
    digest = hashlib.sha1(
        json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:8]
    return TMP_DIR / SEG_CACHE_DIR / f"{safe_name(cache_key, 64)}-{digest}"


def seg_manifest_matches(cache: Path, identity: dict) -> bool:
    try:
        data = json.loads((cache / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("identity") == identity


def write_seg_manifest(cache: Path, identity: dict, sizes: Optional[dict] = None) -> None:
    data = {
        "identity": identity,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    if sizes is not None:
        data["sizes"] = {str(k): int(v) for k, v in sizes.items()}
    with contextlib.suppress(OSError):
        (cache / "manifest.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
        )


def read_seg_sizes(cache: Path) -> dict[int, int]:
    try:
        data = json.loads((cache / "manifest.json").read_text(encoding="utf-8"))
        raw = data.get("sizes") or {}
        return {int(k): int(v) for k, v in raw.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def seg_sizes_on_disk(cache: Path, count: int) -> dict[int, int]:
    out: dict[int, int] = {}
    for i in range(count):
        part = cache / f"{i:05d}.ts"
        with contextlib.suppress(OSError):
            if part.exists():
                out[i] = part.stat().st_size
    return out


def hls_download_to(spec, dest: Path, cfg: dict, log: Callable,
                    on_progress: Optional[Callable] = None,
                    jobs: int = 8, cache_key: str = "",
                    cache_identity: Optional[dict] = None) -> Path:
    """把一次 PlaySpec（HLS 或直链）落到 dest。分片并行、AES-128 解密、FFmpeg 无损封装。"""
    from Crypto.Cipher import AES  # noqa: PLC0415
    from juhe.net import parse_playlist, pick_variant  # noqa: PLC0415

    headers = {k: v for k, v in dict(spec.headers or {}).items() if v}
    headers.setdefault("User-Agent", "Mozilla/5.0")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    key_cache: dict[str, bytes] = {}

    def get_key(uri: str) -> bytes:
        if uri in key_cache:
            return key_cache[uri]
        data = _http_bytes(uri, headers)
        key_cache[uri] = data
        return data

    if str(spec.kind or "") != "hls":
        log("  直链下载…")
        part = dest.with_name(dest.name + ".part")
        got = 0
        with _http_get(spec.url, headers, timeout=(15, 60)) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            t0 = time.time()
            with open(part, "wb") as fh:
                for chunk in resp.iter_content(512 * 1024):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    got += len(chunk)
                    if on_progress and total:
                        speed = got / max(0.01, time.time() - t0)
                        on_progress(min(0.98, got / total),
                                    f"下载 {human_size(got)}/{human_size(total)} {human_size(speed)}/s")
        # P5 / T5.4：`.part` 与 dest 一般同目录，但缓存目录在系统临时盘时也可能跨盘
        _move_into_place(part, dest)
        return dest

    text = _http_text(spec.url, headers)
    pl = parse_playlist(text, spec.url)
    if pl.is_master:
        sub = pick_variant(pl.variants, str(cfg["settings"].get("quality") or ""))
        if not sub:
            raise RuntimeError("主播放列表里没有可用子列表")
        text = _http_text(sub, headers)
        pl = parse_playlist(text, sub)
    segs = pl.segments
    if not segs:
        raise RuntimeError("播放列表没有分片")
    total_dur = sum(float(s.duration or 0) for s in segs)

    reuse_cache = bool(str(cache_key or "").strip())
    identity = dict(cache_identity or {})
    identity.setdefault("key", str(cache_key))
    identity["segments"] = len(segs)
    known_sizes: dict[int, int] = {}
    if reuse_cache:
        # 同一集固定用同一个分片目录：这次没下完，下次接着补，不从头再来。
        # 目录名带身份指纹：换源（切片边界不同）或分片数变了就对不上，宁可整集重下，
        # 也不能拿别的源的分片拼出一部花屏的片子。
        cache = seg_cache_dir(str(cache_key), identity)
        # 同一个「剧名-集数」下若留着别的身份的目录（以前换过源、或站点改了分片数），
        # 直接清掉：既不会拿错分片拼，也不让它越积越多。
        root = cache.parent
        with contextlib.suppress(OSError):
            for old in root.glob(f"{safe_name(str(cache_key), 64)}-*"):
                if old.is_dir() and old != cache:
                    shutil.rmtree(old, ignore_errors=True)
                    log("  清掉旧身份的同集分片缓存（换过源或分片数变了）")
        if cache.exists() and not seg_manifest_matches(cache, identity):
            log("  分片缓存身份对不上（换了源或分片数变了），清空重下")
            shutil.rmtree(cache, ignore_errors=True)
        cache.mkdir(parents=True, exist_ok=True)
        write_seg_manifest(cache, identity)
        known_sizes = read_seg_sizes(cache)
    else:
        cache = Path(tempfile.mkdtemp(prefix="hls_", dir=str(TMP_DIR if TMP_DIR.exists() else None)))
    ok = False
    try:
        init_data = _http_bytes(pl.map_uri, headers) if pl.map_uri else b""
        done_units = [1 if init_data else 0]
        got_bytes = [len(init_data)]
        done_dur = [0.0]
        done_idx: set[int] = set()
        lock = threading.Lock()
        t0 = time.time()
        reused = sum(1 for i in range(len(segs))
                     if (cache / f"{i:05d}.ts").exists()
                     and (cache / f"{i:05d}.ts").stat().st_size > 0)
        if reused:
            log(f"  断点续传：{reused}/{len(segs)} 个分片已在缓存，只补缺的")

        def fetch(idx_seg):
            """单个分片：命中缓存直接用；出错只返回错误，不抛断整集。"""
            idx, seg = idx_seg
            part = cache / f"{idx:05d}.ts"
            if part.exists() and part.stat().st_size > 0:
                size_now = part.stat().st_size
                expect = known_sizes.get(idx)
                if expect is None or int(expect) == size_now:
                    return idx, size_now, float(seg.duration or 0), True, ""
                # 大小跟 manifest 记的不一致：上一次写坏了，删掉重下
                with contextlib.suppress(OSError):
                    part.unlink()
            try:
                data = _http_bytes(seg.url, headers)
                if seg.key and str(seg.key.method).upper() == "AES-128" and seg.key.uri:
                    key = get_key(seg.key.uri)
                    iv = seg.key.iv or int(seg.seq or 0).to_bytes(16, "big")
                    data = _unpad_aes(AES.new(key, AES.MODE_CBC, iv).decrypt(data))
                tmp = part.with_name(part.name + ".part")
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, part)
            except Exception as exc:  # noqa: BLE001
                return idx, 0, 0.0, False, str(exc)[:120]
            return idx, len(data), float(seg.duration or 0), False, ""

        pending = list(enumerate(segs))
        attempt = 0
        while pending and attempt < 3:
            attempt += 1
            if attempt > 1:
                log(f"  补下 {len(pending)} 个缺失分片（第 {attempt} 轮）…")
                time.sleep(min(3.0, 0.8 * attempt))
            failed = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(jobs or 6))) as pool:
                futures = [pool.submit(fetch, t) for t in pending]
                for fut in concurrent.futures.as_completed(futures):
                    idx, size, duration, cached, err = fut.result()
                    if err:
                        failed.append((idx, segs[idx]))
                        continue
                    with lock:
                        if idx in done_idx:
                            continue
                        done_idx.add(idx)
                        done_units[0] += 1
                        got_bytes[0] += 0 if cached else size
                        done_dur[0] += duration
                        if total_dur > 0:
                            frac = done_dur[0] / total_dur
                        else:
                            frac = done_units[0] / max(1, len(segs) + (1 if init_data else 0))
                        speed = got_bytes[0] / max(0.01, time.time() - t0)
                        if on_progress:
                            on_progress(min(0.96, frac),
                                        f"分片 {done_units[0]}/{len(segs)} · {human_size(got_bytes[0])} · {human_size(speed)}/s")
            pending = failed
        if pending:
            raise RuntimeError(f"{len(pending)} 个分片下载失败，分片已留着供下次续传：{cache}")

        concat = cache / "all.ts"
        with open(concat, "wb") as out:
            if init_data:
                out.write(init_data)
            for i in range(len(segs)):
                part = cache / f"{i:05d}.ts"
                if not part.exists():
                    raise RuntimeError(f"缺少分片 {i}")
                with open(part, "rb") as fh:
                    shutil.copyfileobj(fh, out, 1024 * 1024)

        if on_progress:
            on_progress(0.97, "封装为 mp4…")
        ffmpeg, _ffprobe = ffmpeg_paths(cfg)
        if not ffmpeg:
            raise RuntimeError("未找到 ffmpeg，无法封装为 mp4")
        tmp_out = dest.with_name(dest.stem + ".building.mp4")
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(concat),
               "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", str(tmp_out)]
        proc = subprocess.run(cmd, capture_output=True, creationflags=0x08000000)  # noqa: S603
        if proc.returncode != 0:
            proc = subprocess.run(  # noqa: S603
                [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(concat),
                 "-c", "copy", str(tmp_out)],
                capture_output=True, creationflags=0x08000000)
            if proc.returncode != 0:
                tail = (proc.stderr or b"")[-200:].decode("utf-8", "ignore")
                raise RuntimeError(f"ffmpeg 封装失败：{tail}")
        if not tmp_out.exists() or tmp_out.stat().st_size < 256 * 1024:
            raise RuntimeError("封装后的文件异常（过小）")
        # P5 / T5.4：分片缓存目录可能在另一块盘上，落位交给跨盘安全移动
        _move_into_place(tmp_out, dest)
        ok = True
        return dest
    finally:
        if ok or not reuse_cache:
            shutil.rmtree(cache, ignore_errors=True)
        else:
            # 没下完：把已完成分片的真实大小记进 manifest，下次只补缺的、并能识别写坏的
            write_seg_manifest(cache, identity, seg_sizes_on_disk(cache, len(segs)))


def download_by_spec(item: dict, targets: list[EpisodeRef], cfg: dict,
                     log: Callable, progress: Optional[Callable] = None) -> list[Path]:
    """按条目所在片源解析地址再下载；柚子以外的源（野果等）走这条。"""
    source_id = (item.get("source_id") or "").strip()
    if str(JUHE_DIR) not in sys.path:
        sys.path.insert(0, str(JUHE_DIR))
    from juhe.domain import Episode  # noqa: PLC0415

    settings = cfg["settings"]
    material_dir = Path(item.get("material_dir") or settings["material_dir"])
    material_dir.mkdir(parents=True, exist_ok=True)
    name = safe_name(item["name"])
    quality = str(settings.get("quality") or "")
    parallel = min(max(1, len(targets)), episode_parallel(cfg))
    jobs = segment_jobs(cfg, parallel)

    def worker(ep: EpisodeRef, tick: Callable) -> Path:
        target = material_dir / f"{name}-{ep.index}.mp4"
        if target.exists() and target.stat().st_size > 1024 * 1024:
            log(f"  第 {ep.index} 集已在素材目录，跳过下载")
            tick(1.0, f"第 {ep.index} 集已存在")
            return target
        log(f"  解析第 {ep.index} 集播放地址（{source_id}）…")
        tick(0.02, f"第 {ep.index} 集解析地址")
        episode = Episode(index=ep.index, name=ep.name, url=ep.url,
                          episode_id=ep.episode_id, locked=ep.locked,
                          duration=ep.duration)
        # 每次解析用一个新的 CatalogService：它内部带 HTTP 会话，多集共用一个
        # 在并发下会互相踩（cookie/session 状态不属于线程安全范畴）。
        catalog = juhe_catalog()
        spec = catalog.resolve(source_id, episode, 0, quality)
        if not getattr(spec, "url", ""):
            raise RuntimeError(f"第 {ep.index} 集没有解析到播放地址")

        def on_sub(fraction: float, text: str, _ep=ep) -> None:
            tick(0.03 + 0.95 * max(0.0, min(1.0, fraction)), f"第 {_ep.index} 集 {text}")

        log(f"  下载第 {ep.index} 集…")
        try:
            hls_download_to(spec, target, cfg, log, on_sub, jobs,
                            cache_key=f"{name}-{ep.index}",
                            cache_identity={"provider": "juhe",
                                            "source": source_id,
                                            "episode": ep.index})
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"第 {ep.index} 集下载失败：{exc}") from exc
        if not target.exists():
            raise RuntimeError(f"第 {ep.index} 集下载后没有生成文件")
        size = target.stat().st_size
        if size < 1024 * 1024:
            raise RuntimeError(f"第 {ep.index} 集文件过小（{human_size(size)}），可能下载不完整")
        log(f"  第 {ep.index} 集完成：{target.name}（{human_size(size)}）")
        tick(1.0, f"第 {ep.index} 集完成")
        return target

    return _download_episodes(item, targets, cfg, log, progress, worker, label="下载")


def download_catalog(item: dict, targets: list[EpisodeRef], cfg: dict,
                     log: Callable, progress: Optional[Callable] = None) -> list[Path]:
    """按片源分派下载：柚子沿用已验证的专用链路，其他源走通用解析+下载。"""
    source_id = (item.get("source_id") or "youzi").strip()
    if item.get("kind") == "localhttp" or source_id == "localhttp":
        # 本机 HTTP 片源：素材照 `剧名-集数.mp4` 落盘，后面的合并/入库完全一致
        from engine import localhttp as _localhttp
        return _localhttp.download(item, targets, cfg, log, progress)
    if source_id == "youzi":
        return download_youzi(item, targets, cfg, log, progress)
    return download_by_spec(item, targets, cfg, log, progress)


# --------------------------------------------------------------------------
# Telegram：检查与下载（通过 tdl，不碰下载器的 GUI 会话）
# --------------------------------------------------------------------------
def tdl_exe(cfg: dict) -> Path:
    raw = str(cfg["settings"].get("tdl_exe") or TDL_EXE)
    return Path(raw)


def run_tdl(args: list[str], cfg: dict, timeout: int = 180) -> subprocess.CompletedProcess:
    exe = tdl_exe(cfg)
    if not exe.exists():
        raise RuntimeError(f"找不到 tdl：{exe}")
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cmd = [str(exe), *args, "-n", str(cfg["settings"].get("tdl_namespace") or "default")]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def dir_usage(path: Path) -> tuple[int, int]:
    """一个目录里现有文件的总字节数与文件个数（用来量 tdl 正在往下写的进度）。"""
    total = 0
    count = 0
    with contextlib.suppress(OSError):
        for p in path.iterdir():
            with contextlib.suppress(OSError):
                if p.is_file():
                    total += p.stat().st_size
                    count += 1
    return total, count


def run_tdl_polled(args: list[str], cfg: dict, timeout: int,
                   on_tick: Optional[Callable] = None,
                   interval: float = 0.8) -> subprocess.CompletedProcess:
    """跑一次 tdl，边跑边按固定间隔回报（给界面看进度）。

    tdl 是阻塞的：一条 `download` 要跑几分钟，capture_output 期间什么都看不到，
    界面进度条只能干停在起点——v1.15.14 起把它放工作线程，主线程每 0.8 秒
    数一下暂存目录长了多少，下载过程中进度才会真的走。
    超时/失败照样沿用 run_tdl 的语义（原异常原样回抛）。
    """
    box: dict = {}

    def _worker() -> None:
        try:
            box["proc"] = run_tdl(args, cfg, timeout=timeout)
        except BaseException as exc:      # noqa: BLE001 - 原样交给调用方
            box["err"] = exc

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()
    while True:
        worker.join(interval)
        if not worker.is_alive():
            break
        if on_tick is not None:
            with contextlib.suppress(Exception):
                on_tick()
    if "err" in box:
        raise box["err"]
    return box["proc"]


def tg_episode_of(filename: str) -> int:
    """从 Telegram 文件名里认集数。

    频道里的片子多是被转发过的名字：「12月23日 (4)(22).mp4」里最后那个括号才是集数；
    「22.mp4」这种纯数字也认；「12月23日 (4).mp4」只有一个括号，那是批次号，认不出返回 0。
    """
    stem = Path(str(filename or "")).stem
    nums = re.findall(r"[（(]\s*(\d{1,4})\s*[)）]", stem)
    if len(nums) >= 2:
        return int(nums[-1])
    m = re.fullmatch(r"\s*(\d{1,4})\s*", stem)
    return int(m.group(1)) if m else 0


def _tg_norm(s: str) -> str:
    """剧名归一化：去空白、书名号、井号、标点，用来比对频道正文里的剧名。"""
    return re.sub(r"[\s《》#、·,，:：|｜()（）\[\]【】\-—_]+", "", str(s or "")).lower()


def _tg_subseq(short: str, long: str) -> bool:
    """短名字的每个字是否**按原顺序**散落在长名字里（中间被插进几个字）。

    v1.15.3 加：条目名常比频道正文少一段。用户记的是「琼明暗黑版」，正文写的是
    「琼明神女录暗黑版」——不是子串、前 5 字也不同、字数又不到 6 走不了相似度，
    三条老规则全都够不着，于是搜到了消息也判成「不是这部剧」。
    约束：短名至少 4 字（2~3 字的「妈妈」这类太宽，会串剧），多出来的字不超过 6 个。
    """
    a, b = (short, long) if len(short) <= len(long) else (long, short)
    if len(a) < 4:
        return False
    extra = len(b) - len(a)
    if extra <= 0 or extra > 6:
        return False
    it = iter(b)
    return all(ch in it for ch in a)


def _tg_span_match(text: str, want: str, slack: int = 6) -> str:
    """在正文里截出「want 的字按序出现、中间只多插了不超过 slack 个字」的那一段。

    正文常常不写书名号（`琼明神女录 暗黑版 第1集`），条目名又比它少一段，
    这时没有候选名可以比对，只能从正文里把这一段原样抠出来当剧名。
    广告号的长文案里两端的字离得很远，跨度超过 len(want)+slack 就不认，避免串到无关消息。
    """
    if len(want) < 4 or not text:
        return ""
    limit = len(want) + slack
    for start, ch in enumerate(text):
        if ch != want[0]:
            continue
        pos, i = start, 0
        while pos < len(text) and i < len(want):
            if text[pos] == want[i]:
                i += 1
            pos += 1
        if i == len(want) and (pos - start) <= limit:
            return text[start:pos]
    return ""


def _tg_same(a: str, b: str) -> bool:
    """两个剧名是不是同一部。条目名常带频道后缀（`…黄果`），正文只写剧名，所以允许多字前缀互认；
    频道小编还常写错一个字（`我的同体育老师妈妈`），长度相近、整体高度相似也算同一部；
    条目名比正文少了中间一段（`琼明暗黑版` / `琼明神女录暗黑版`）按逐字子序列认。"""
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a in b or b in a):
        return True
    n = min(len(a), len(b))
    if n >= 5 and a[:n] == b[:n]:
        return True
    if _tg_subseq(a, b):
        return True
    if n >= 6 and abs(len(a) - len(b)) <= 1:
        return difflib.SequenceMatcher(None, a, b).ratio() >= 0.88
    return False


_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn_int(s: str) -> int:
    """把「7」「十二」「二十」这类集数写法转成数字，认不出返回 0。"""
    s = str(s or "").strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    if s in _CN_NUM:
        return _CN_NUM[s]
    if "十" in s:
        a, _, b = s.partition("十")
        return _CN_NUM.get(a, 0) * 10 + (_CN_NUM.get(b, 0) if b else 0)
    return 0


def _tg_ep_range(text: str) -> tuple[int, int]:
    """从正文里认这一批是第几集到第几集：`EP3-7`、`第2-6集`、`EP12`、`第十二集` 都认；
    再带上「全10集」的总数兜底（有的号一次把 10 集全发出来）。认不到返回 (0, 0)。"""
    t = str(text or "")
    total = 0
    m = re.search(r"全\s*(\d+)\s*集", t)
    if m:
        total = int(m.group(1))
    num = r"([0-9一二三四五六七八九十]{1,3})"
    for pat in (rf"EP\s*{num}\s*[-–—~至到]\s*{num}",
                rf"第\s*{num}\s*[-–—~至到]\s*{num}\s*集"):
        m = re.search(pat, t, re.I)
        if m:
            a, b = _cn_int(m.group(1)), _cn_int(m.group(2))
            if a and b:
                return min(a, b), max(max(a, b), total)
    for pat in (rf"EP\s*{num}", rf"第\s*{num}\s*集"):
        m = re.search(pat, t, re.I)
        if m:
            n = _cn_int(m.group(1))
            if n:
                return n, max(n, total)
    return 0, 0


def _tg_ep_readings(text: str, filename: str, index: int,
                    titles: Iterable[str]) -> dict:
    """一条视频的**两套集号读法**（P1，v1.15.13）。

    - 正文读法：正文里写了区间（`EP1-3`/`第5集`），这条是相册里的第 `index` 个 →
      `start + index`；
    - 文件名读法：文件名自己带的集数（`剧名第6集.mp4` / `(22).mp4` / `6.mp4`）。

    只有「文件名里**也出现了这部剧的名字**」时，文件名里的数字才算第二套读法。
    频道里大量是 `12月23日 (4)(22).mp4` 这种批次号名字，没有剧名上下文——那不是
    「另一套读法」，只是转发的批次编号，按正文走（老行为一个字节都没改）。
    返回 `{"text": n, "file": m, "conflict": bool, "why": str}`：
    `conflict=True` 表示两套都读得出、数字不同、且都指向这部剧 → 谁也不能信。
    """
    start, _end = _tg_ep_range(text)
    text_ep = start + index if start else 0
    stem = Path(str(filename or "")).stem
    file_ep = _tg_ep_range(stem)[0] or tg_episode_of(stem)
    same_show = False
    norm_stem = _tg_norm(stem)
    for t in titles:
        want = _tg_norm(t)
        if want and len(want) >= 2 and want in norm_stem:
            same_show = True
            break
    conflict = bool(text_ep and file_ep and file_ep != text_ep and same_show)
    why = ""
    if conflict:
        why = f"正文读成第 {text_ep} 集、文件名读成第 {file_ep} 集，文件名里也写着这部剧，按标题判不出"
    return {"text": text_ep, "file": file_ep, "conflict": conflict, "why": why}


def tgsearch_exe(cfg: dict) -> Path:
    raw = str(cfg["settings"].get("tgsearch_exe") or TGSEARCH_EXE)
    return Path(raw)


# 下载器的会话库（bbolt）同一时刻只能被一个进程打开，多开就都超时
_TGSEARCH_LOCK = threading.Lock()
# (频道, 关键词) → 频道搜索结果，同一轮里重复问同一个词就不必再起进程
_TG_SEARCH_MEM: dict[tuple[str, str], dict] = {}


def _tg_is_video(media: dict) -> bool:
    """搜索结果里的一条媒体是不是视频（相册里混着封面图）。"""
    if not isinstance(media, dict):
        return False
    if str(media.get("kind") or "") == "photo":
        return False
    ext = str(media.get("ext") or "").strip().lower()
    if ext:
        return ("." + ext.lstrip(".")) in VIDEO_EXTS
    return Path(str(media.get("file") or "")).suffix.lower() in VIDEO_EXTS


def _tg_is_global(ref: str) -> bool:
    """「没指定频道」= 空串或 "0"：让 tgsearch 在全部会话里搜（messages.searchGlobal）。"""
    s = str(ref or "").strip()
    return s in ("", "0")


def _tg_chat_ref(hit: dict) -> str:
    """从一条命中反推这个会话怎么填进 `telegram_chat`。

    有用户名就用 `t.me/用户名`（浏览器能打开，tdl / tgsearch 都认）；
    没有用户名（私有频道、群）退成数字 ID，两边的参数都能解析。
    """
    user = str(hit.get("chatUsername") or "").strip()
    if user:
        return "t.me/" + user
    cid = hit.get("chatId")
    if isinstance(cid, int) and cid:
        return str(cid)
    return str(cid or "").strip()


def _tg_search(chat: str, query: str, cfg: dict, limit: int = 100,
               timeout: int = 120) -> dict:
    """调用 Telegram 下载器自带的频道搜索，返回它的结果 JSON。

    走的是 messages.search（服务端筛关键词），一条请求就够，不会像整段导出那样
    被限速卡住；命中的相册里会连带把封面图和视频一起补回来。

    注意：下载器的会话库是 bbolt（独占文件锁），两个 tgsearch 进程同时开就都报
    `open bolt: timeout`，所以这里必须串行——真正的并发要靠 tgsearch 自己批量处理。
    """
    key = (str(chat), str(query))
    hit = _TG_SEARCH_MEM.get(key)
    if hit is not None:
        return hit
    with _TGSEARCH_LOCK:
        page = _tg_search_once(chat, query, cfg, limit, timeout)
    _TG_SEARCH_MEM[key] = page
    return page


def tg_prefetch_searches(pairs: list[tuple[str, str]], cfg: dict,
                         log: Optional[Callable] = None, jobs: int = 3) -> int:
    """把多条 (频道, 关键词) 搜索塞进同一个 tgsearch 进程并发跑，结果存内存备用。

    会话库只能被一个进程打开，所以并发必须发生在进程内（`-batch` + `-jobs`）。
    实测 5 条：逐条起 5 个进程 19.2 秒，一个进程 3 路 7.2 秒。
    失败不抛异常：逐条处理时会自己再搜一次。
    """
    # chat 允许为空：空 = 跨全部会话搜（清单里没填频道的条目就是这样问的）
    todo = [(str(c or ""), str(q)) for c, q in pairs if q]
    todo = [p for p in todo if p not in _TG_SEARCH_MEM]
    if len(todo) < 2:
        return 0
    exe = tgsearch_exe(cfg)
    if not exe.exists():
        return 0
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    req = TMP_DIR / "tg_batch_req.json"
    out = TMP_DIR / "tg_batch_out.json"
    with contextlib.suppress(OSError):
        out.unlink()
    req.write_text(json.dumps([{"chat": c, "q": q, "limit": 100,
                                # 跨会话的那几条和单条搜一样要 media 过滤，
                                # 否则预搜塞进来的是一堆没有视频的文字帖，
                                # 按 (chat, 关键词) 命中缓存后还会盖掉真结果。
                                "kind": "all" if str(c).strip() and not _tg_is_global(c)
                                        else "media"} for c, q in todo],
                              ensure_ascii=False), encoding="utf-8")
    timeout = int(cfg["settings"].get("telegram_search_timeout") or 120)
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cmd = [str(exe), "-batch", str(req), "-jobs", str(max(1, min(int(jobs), 5))),
           "-limit", "100", "-timeout", str(timeout), "-out", str(out)]
    with _TGSEARCH_LOCK:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout * 2 + 60, env=env,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            if log:
                log("  批量频道搜索超时了，改回逐条搜")
            return 0
    if not out.exists():
        if log:
            detail = (proc.stderr or proc.stdout or "").strip()[-200:]
            log(f"  批量频道搜索没给出结果（{detail or '无输出'}），改回逐条搜")
        return 0
    rows = _tg_read_out(out)
    got = 0
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("ok") and isinstance(row.get("page"), dict):
            key = (str(row.get("chat") or ""), str(row.get("query") or ""))
            _TG_SEARCH_MEM[key] = row["page"]
            got += 1
    return got


_TG_EVIDENCE_MAGIC = "# tgsearch-evidence v1"


def _tg_read_snapshot(path: Path) -> tuple[dict, object]:
    """读 tgsearch 的 `-out` 文件，返回 `(meta, payload)`。

    上游 0.3.1 起落盘的是「证据快照」单文件（见 tgsearch `internal/evidence`）：
    `# tgsearch-evidence v1` 一行头标记、一行 meta JSON、一个空行、然后是正文。
    正文才是我们真正要的东西（hits / pages / hasMore / nextCursor）。

    v1.15.19 起按这个真结构读，不再「从前往后找第一段能解析的」——那种猜法在
    正文是多行缩进 JSON 时靠空行侥幸命中，头区一旦多出字段就整段读成 meta，
    表现为「搜到了却显示没搜到」。老版本（0.3.0 及更早）的裸 JSON 仍然照吃。
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}, {}
    text = raw.lstrip("\ufeff")
    if text.startswith(_TG_EVIDENCE_MAGIC):
        parts = text.split("\n\n", 1)
        if len(parts) == 2:
            head, body_raw = parts
        else:
            # 没有空行分隔（早期自造样本、或上游哪天省了这个空行）：
            # 头两行仍是 magic + meta，剩下的整体当正文，别整份读失败。
            head, body_raw = text, ""
            if "\n" in text:
                rest = text.split("\n", 1)[1]
                meta_line, sep2, tail = rest.partition("\n")
                head = _TG_EVIDENCE_MAGIC + "\n" + meta_line
                body_raw = tail if sep2 else ""
        head_lines = head.split("\n")
        try:
            meta = json.loads(head_lines[1]) if len(head_lines) > 1 else {}
        except Exception:      # noqa: BLE001
            meta = {}
        try:
            body = json.loads(body_raw)
        except Exception:      # noqa: BLE001
            body = {}
        if isinstance(meta, dict) and isinstance(body, (dict, list)):
            return meta, body
    try:
        return {}, json.loads(text)
    except Exception:      # noqa: BLE001
        return {}, {}


def _tg_read_out(path: Path):
    """只取 payload（批量模式、老调用点用；meta 由 `_tg_read_snapshot` 给出）。"""
    return _tg_read_snapshot(path)[1]


def _tg_page_next(page: dict) -> tuple[str, bool]:
    """按 A-001 契约算出「下一页怎么走、还要不要走」。

    `hasMore=false ⇒ nextCursor 必为空串`是上游承诺（v0.5.2 实测成立：到底那页
    的游标确实是 `""`）。万一上游犯规留了残留游标，也不许拿它接着翻——空转会把
    第一页再搜一遍。没有 `hasMore` 的老样本（≤0.3.0）按「有游标就还能翻」处理。
    """
    if not isinstance(page, dict):
        return "", False
    more = bool(page.get("hasMore", True))
    cursor = str(page.get("nextCursor") or "").strip()
    if not more or not cursor:
        return "", False
    return cursor, True


def _tg_search_cmd(exe: Path, chat: str, query: str, limit: int, timeout: int,
                   out: Path, pages: int = 1, cursor: str = "") -> list[str]:
    """拼一次 tgsearch 调用的命令行（纯函数，好钉测试）。

    `-pages` / `-cursor` 两个旗标在**两种模式都认**：v0.5.2 源码里 `run()` 把
    `pages, cursor` 同时喂给 `-global` 与 `-chat` 两条路（`cmd/tgsearch/main.go`
    的 `run(*chat, *query, *kind, *searchCursor, *pages, …)`）。所以单频道也按
    上游真实能力传，不再只给全局搜索开翻页——v1.15.18 及以前只给全局传，单频道
    永远只吃第一页。

    不传 `-pages`（或 1）与空 `-cursor` 时命令行与旧版逐字一致，吃 0.3.0 的行为不变。
    """
    ref = str(chat or "").strip()
    if _tg_is_global(ref):
        # 没填频道：让 tgsearch 走 messages.searchGlobal，在账号能访问的
        # 全部会话里搜；每条命中自带 chatId/chatTitle，由调用方挑会话。
        #
        # 必须带 `-kind media`（2026-12-31 实测，关键词「双生」）：
        #   不加：命中 100 条 / 其中视频文件 0 个 / 正文含「双生」的 1 条；
        #   加了：命中  20 条 / 其中视频文件 44 个 / 正文含「双生」的 5 条。
        # 原因是全局搜索的默认排序按频道热度混排文字和图片，头部 100 条会被
        # 几个高频刷屏频道占满；追更只认视频文件，于是整批被过滤掉，界面报
        # 「全部会话里没搜到」。单频道搜（messages.search）范围小、命中的就是
        # 该频道的剧本帖，所以「填了频道就能搜到」。
        cmd = [str(exe), "-global", "-q", query, "-kind", "media", "-limit", str(limit),
               "-timeout", str(timeout), "-out", str(out)]
    else:
        cmd = [str(exe), "-chat", ref, "-q", query, "-limit", str(limit),
               "-timeout", str(timeout), "-out", str(out)]
    # 可翻页（2026-12-31 / v1.15.19 扩到单频道）：带 cursor 时它接着上次的
    # nextCursor 往下搜——全局是 `rate|peerId|peerKind|offsetId`，会话内是
    # `0|chatId|chat|offsetId`，一律原样回传、不改写。
    if int(pages or 1) > 1:
        cmd += ["-pages", str(int(pages))]
    if str(cursor or "").strip():
        cmd += ["-cursor", str(cursor).strip()]
    return cmd


def _tg_search_once(chat: str, query: str, cfg: dict, limit: int,
                    timeout: int, pages: int = 1, cursor: str = "") -> dict:
    exe = tgsearch_exe(cfg)
    if not exe.exists():
        raise RuntimeError(f"找不到频道搜索工具：{exe}")
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    tag = hashlib.md5(f"{chat}|{query}".encode("utf-8")).hexdigest()[:10]
    out = TMP_DIR / f"tg_s_{tag}.json"
    with contextlib.suppress(OSError):
        out.unlink()
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cmd = _tg_search_cmd(exe, chat, query, limit, timeout, out, pages=pages, cursor=cursor)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout + 30, env=env,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"频道搜索超过 {timeout} 秒没返回：多半被 Telegram 限速了，过一会儿再试")
    if proc.returncode != 0 or not out.exists():
        detail = (proc.stderr or proc.stdout or "").strip()[-300:]
        up = detail.upper()
        if "FLOOD" in up:
            raise RuntimeError(f"Telegram 限流了（{detail[:80]}），过一会儿再检查")
        if "登录" in detail or "AUTH" in up or "SESSION" in up or "NOT LOGGED" in up:
            raise RuntimeError(f"Telegram 下载器还没登录：{detail[:120]}")
        if "打开会话存储" in detail or "OPEN BOLT" in up or "BOLT" in up:
            # 会话库是 bbolt 独占锁：下载器开着时另一个进程要等锁。
            # 新版 tgsearch 会复制一份快照继续跑，走到这里说明连快照都没拿到。
            raise RuntimeError(
                "Telegram 会话库被下载器占用，这次没拿到快照（下载器可能正在写会话）。"
                "稍后点「重试选中」即可；反复出现就先关掉下载器再检查")
        raise RuntimeError(f"频道搜索失败：{detail or '没有输出'}")
    meta, data = _tg_read_snapshot(out)
    if not isinstance(data, dict):
        raise RuntimeError("频道搜索返回的 JSON 格式不认识")
    if meta:
        # 头区是上游自证：哪个版本、走的是直连还是本地快照、源库多旧、有没有告警。
        # 挂在 `_evidence` 下只增不改，下游老代码看不到它也不受影响。
        try:
            data = dict(data)
            data["_evidence"] = {
                "tool": meta.get("tool"),
                "version": meta.get("version"),
                "status": meta.get("status"),
                "readMode": meta.get("readMode"),
                "dataAgeSeconds": meta.get("dataAgeSeconds"),
                "warnings": meta.get("warnings") or [],
                "sha256": meta.get("sha256"),
                "size": meta.get("size"),
            }
        except Exception:      # noqa: BLE001
            pass
    return data


def _tg_queries(name: str) -> list[str]:
    """条目名 → 搜索关键词候选。

    频道正文里写的是剧名本身，而条目名常带频道后缀（`…黄果`），小编还常写错一个字，
    所以先搜全名，没结果再逐字去掉尾巴（先去 3 字、再去 2 字、再去 1 字），
    最后退到前 8 个字。顺手试探几次比死等一次强。最多试 4 个。
    """
    n = re.sub(r"[《》#＃]", "", str(name or ""))
    n = re.sub(r"\s+", " ", n).strip()
    if not n:
        return []
    cands = [n]
    for cut in (3, 2, 1):
        if len(n) - cut >= 4:
            cands.append(n[: len(n) - cut])
    if len(n) > 8:
        cands.append(n[:8])
    seen: set[str] = set()
    out: list[str] = []
    for c in cands:
        c = c.strip()
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out[:4]


def _tg_put_ep(mine: dict[int, dict], ep: int, vid: dict, exact: bool = False) -> None:
    """同一集可能被重发过、也可能搜到名字相近的别的剧：

    正文剧名完全一致的优先，其次同名同集留消息 ID 大的（更晚发布）。
    """
    ep = int(ep)
    if ep <= 0:
        return
    cur = mine.get(ep)
    if cur is not None:
        if cur.get("exact") and not exact:
            return
        if int(vid["id"]) <= int(cur["id"]):
            return
    mine[ep] = {"id": int(vid["id"]), "file": str(vid.get("file") or ""),
                "ep": ep, "exact": bool(exact),
                "dur": int(vid.get("duration") or 0),
                "size": int(vid.get("size") or 0)}


def _tg_season_ok(text: str, want_season: int) -> bool:
    """正文里明写了「第 N 季」且与条目不是同一季时，这条命中不算这部剧的这一季。

    频道里常把一部剧的第 2、3 季发在同一个频道，正文又都写着剧名，不分开的话
    「第二季到第 10 集」会被算成第三季的进度，第三季就会显示 10 集、待补数字全错。
    正文没写季号的一律放行（老行为），只有明写且对不上才剔。
    """
    got = season_from_name(text)
    return not got or got == want_season


def _tg_group_hits(hits: list[dict], name: str) -> dict[str, dict]:
    """把搜索结果按「正文里的剧名」分组，每组 = 频道里的一条片源线。

    一个关键词经常能同时命中部剧（`妈妈` → 七八部），或者同一部剧的正式版和
    「…黄果版」。合并成一条就只剩一个候选、用户没法挑，所以这里先分组，
    每组各成一候选：{归一名: {"title": 展示名, "eps": {集: rec}, "hits": 命中条数}}。
    """
    want = _tg_norm(name)
    want_season = season_from_name(name)
    groups: dict[str, dict] = {}
    for hit in hits or []:
        if not isinstance(hit, dict):
            continue
        text = str(hit.get("text") or "")
        if want_season and not _tg_season_ok(text, want_season):
            continue
        album = [m for m in (hit.get("album") or []) if _tg_is_video(m)]
        if not album and _tg_is_video(hit):
            album = [hit]
        if not album:
            continue

        tm = re.search(r"《\s*([^》]{1,80}?)\s*》", text)
        cands = [p.strip() for p in re.split(r"[/|｜、,，]", tm.group(1))] if tm else []
        cand = next((c for c in cands if _tg_same(_tg_norm(c), want)), cands[0] if cands else "")
        ok = any(_tg_same(_tg_norm(c), want) for c in cands)
        if not ok and want:
            # 书名号里写法不同，或者干脆不写书名号：正文里出现完整剧名也算
            ok = len(want) >= 4 and want in _tg_norm(text)
        if not ok and want:
            # 正文没书名号、条目名又少一段（「琼明暗黑版」/「琼明神女录 暗黑版 第1集」）：
            # 按「字按序出现、中间只多插几个字」截出正文里那一段，当成正文剧名。
            span = _tg_span_match(_tg_norm(text), want)
            if span:
                cand, ok = span, True
        if not ok:
            continue
        exact = bool(want) and ((bool(cand) and _tg_norm(cand) == want)
                                or (not cand and want in _tg_norm(text)))
        title = cand or (name if _tg_norm(name) and _tg_norm(name) in _tg_norm(text) else "")
        if not title:
            continue
        key = _tg_norm(title) or title
        group = groups.setdefault(key, {"title": title, "eps": {}, "hits": 0})
        if cand and _tg_title_score(cand, name) > _tg_title_score(group["title"], name):
            group["title"] = cand
        group["hits"] += 1

        start, end = _tg_ep_range(text)
        album.sort(key=lambda m: int(m.get("id") or 0))
        if start:
            for i, m in enumerate(album):
                ep = start + i
                if end and ep > end:
                    break
                got = _tg_ep_readings(text, m.get("file") or "", i, (name, title))
                if got["conflict"]:
                    # P1（v1.15.13）：两套读法都指这部剧、集号却不一样，按标题也判不出。
                    # 这种**不许猜**：不进集表 → 不会被下载 → 原成片一个字节都不动，
                    # 只挂一条「待人工」等人来看。
                    group.setdefault("pending", []).append({
                        "title": title,
                        "file": str(m.get("file") or ""),
                        "msg_id": int(m.get("id") or 0),
                        "ep_text": int(got["text"]),
                        "ep_file": int(got["file"]),
                        "why": got["why"],
                    })
                    continue
                _tg_put_ep(group["eps"], ep, m, exact)
            continue
        # 正文没写集数：退回每个视频自己的文件名
        for m in album:
            got = _tg_ep_readings("", m.get("file") or "", 0, (name, title))
            if got["file"]:
                _tg_put_ep(group["eps"], got["file"], m, exact)
    return groups


def _tg_parse_hits(hits: list[dict], name: str,
                   pending_out: Optional[list] = None) -> tuple[dict[int, dict], str]:
    """把搜索结果解析成 {集数: {id, file, ep}}。

    正文认剧名 + 集数区间（`EP1-3集`、`第39集`、`全10集`），同相册的视频按消息 ID
    升序对到「起始集 + i」；正文没写集数时退回读视频文件名里的集数。
    同一集被重发过就留消息 ID 大的那条（更晚发布）；不同剧名的命中会各成一组，
    这里为了「检查」把各组拼成一条完整集数表。

    `pending_out`（v1.15.13）：给了就把「集号冲突待人工」的条目追加进去——
    那些条目**没有**进返回的集表，所以不会被下载、不会碰原成片。
    """
    mine: dict[int, dict] = {}
    title_hit = ""
    for group in _tg_group_hits(hits, name).values():
        if pending_out is not None and group.get("pending"):
            pending_out.extend(group["pending"])
        if group["eps"] and not title_hit:
            title_hit = group["title"]
        _tg_merge_eps(mine, group["eps"])
    return mine, title_hit


def _tg_merge_eps(dst: dict[int, dict], src: dict[int, dict]) -> None:
    """把 src 里的集并进 dst：正文剧名完全一致的优先，其余留消息 ID 大的（更晚发布）。"""
    for ep, rec in src.items():
        cur = dst.get(ep)
        if cur is None:
            dst[ep] = dict(rec)
            continue
        if cur.get("exact") and not rec.get("exact"):
            continue
        if int(rec["id"]) > int(cur["id"]):
            dst[ep] = dict(rec)


def _tg_chain_ok(mine: dict[int, dict]) -> bool:
    """第 1 集到最新一集之间有没有缺口。有缺口就不能算是「找全了」。"""
    if not mine:
        return False
    return all(ep in mine for ep in range(1, max(mine) + 1))


def _tg_drop_clips(mine: dict[int, dict], log: Callable) -> list[int]:
    """剔掉「片段」。

    有的频道某一集只发了 2 分钟的切片（文件名写着 `(00h00m00s-00h02m00s)`），
    直接拼进几百集/几 GB 的成片会把整部剧搞坏。明显短于同剧其它集的先剔掉，
    并把集号还回去——调用方要在结果里说清楚，不能让用户以为已经追齐了。
    """
    durs = [int(r.get("dur") or 0) for r in mine.values() if int(r.get("dur") or 0)]
    if len(durs) < 3:
        return []
    durs.sort()
    med = durs[len(durs) // 2]
    if med < 240:              # 整部剧本来就短，按片段算会误杀
        return []
    floor = max(120, int(med * 0.4))
    dropped = [ep for ep in sorted(mine) if 0 < int(mine[ep].get("dur") or 0) < floor]
    for ep in dropped:
        log(f"    第 {ep} 集只有 {int(mine[ep]['dur'])} 秒（这部剧其它集一般 {med} 秒），当片段跳过")
        mine.pop(ep, None)
    return dropped


def _tg_title_score(cand: str, want: str) -> float:
    """正文里的剧名跟条目名有多像（0~1）。用来在多条线里挑「就是这一部」的那条。"""
    a, b = _tg_norm(cand), _tg_norm(want)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _tg_title_suggestions(hits: list[dict], name: str,
                          limit: int = 3) -> list[dict]:
    """从命中消息里挑出「正文剧名」，按跟条目名的相似度排序，供认不出时给用户提示。

    只收带视频的命中（广告号的长文案一律没有视频），正文剧名优先取书名号里的，
    没收书名号就用 `_tg_span_match` 从正文里抠。
    """
    want = _tg_norm(name)
    if not want:
        return []
    seen: dict[str, dict] = {}
    for hit in hits or []:
        if not isinstance(hit, dict):
            continue
        album = [m for m in (hit.get("album") or []) if _tg_is_video(m)]
        if not album and not _tg_is_video(hit):
            continue
        text = str(hit.get("text") or "")
        titles: list[str] = []
        tm = re.search(r"《\s*([^》]{1,80}?)\s*》", text)
        if tm:
            titles = [p.strip() for p in re.split(r"[/|｜、,，]", tm.group(1)) if p.strip()]
        if not titles:
            span = _tg_span_match(_tg_norm(text), want)
            if span:
                titles = [span]
        for t in titles:
            key = _tg_norm(t)
            if not key or key == want:
                continue
            score = _tg_title_score(t, name)
            if score < 0.45:
                continue
            rec = {"title": t, "score": round(score, 3),
                   "chat_title": str(hit.get("chatTitle") or ""),
                   "chat": _tg_chat_ref(hit)}
            cur = seen.get(key)
            if cur is None or rec["score"] > cur["score"]:
                seen[key] = rec
    return sorted(seen.values(), key=lambda r: -r["score"])[:limit]


def _tg_locate_chat(item: dict, cfg: dict, log: Callable, title: str,
                    queries: Optional[list[str]] = None,
                    hint: Optional[dict] = None) -> str:
    """条目没填频道时：在全部会话里按剧名搜，认出哪个会话有这部剧并写回条目。

    下载器前端本来就是这么搜的（`chatId = 0` → messages.searchGlobal），只是
    tgsearch 以前强制 `-chat`，追更这边也跟着要求必填。这里把跨会话结果按
    chatId 分桶，每桶跑一遍现有的「剧名 + 集数」解析，按（剧名相似度、最大集数、
    集数条数）挑最像的一桶锁定，之后照原单频道流程走。

    `hint`（可选）回填「认不出」时的线索：正文里更像的剧名与它所在频道，
    由调用方拼进错误说明，省得用户只看到一句「没认出」。
    """
    queries = (queries or _tg_queries(title))[:2]
    limit = max(10, min(100, int(cfg["settings"].get("telegram_search_limit") or 100)))
    seconds = int(cfg["settings"].get("telegram_search_timeout") or 60)
    if not queries:
        return ""
    buckets: dict[int, dict] = {}
    all_hits: list[dict] = []
    for q in queries:
        log(f"  没填频道，在全部会话里搜「{q}」…")
        try:
            page = _tg_search("", q, cfg, limit, seconds)
        except Exception as exc:      # noqa: BLE001 - 定位不成就让调用方报错，别抛穿
            log(f"    {exc}")
            continue
        per: dict[int, list[dict]] = {}
        for hit in page.get("hits") or []:
            if not isinstance(hit, dict):
                continue
            all_hits.append(hit)
            try:
                cid = int(hit.get("chatId") or 0)
            except (TypeError, ValueError):
                cid = 0
            if cid:
                per.setdefault(cid, []).append(hit)
        for cid, hits in per.items():
            found, hit_title = _tg_parse_hits(hits, title)
            if not found:
                continue
            slot = buckets.setdefault(cid, {"eps": {}, "title": hit_title or title,
                                            "chat": _tg_chat_ref(hits[0]),
                                            "chat_title": str(hits[0].get("chatTitle") or ""),
                                            "hits": 0})
            _tg_merge_eps(slot["eps"], found)
            slot["hits"] += len(hits)
            if _tg_title_score(hit_title or title, title) > _tg_title_score(slot["title"], title):
                slot["title"] = hit_title or title

    best_id = 0
    best_key: Optional[tuple] = None
    for cid, slot in buckets.items():
        if not slot["eps"] or not slot["chat"]:
            continue
        score = _tg_title_score(slot["title"], title)
        if score < 0.6:            # 名字不像的不算「这部剧」，宁可让用户自己填频道
            continue
        key = (round(score, 6), max(slot["eps"]), len(slot["eps"]))
        if best_key is None or key > best_key:
            best_id, best_key = cid, key
    if not best_id:
        log("    全部会话里没认出这部剧属于哪个频道")
        if hint is not None:
            sugg = _tg_title_suggestions(all_hits, title)
            if sugg:
                top = sugg[0]
                hint["suggest"] = top["title"]
                hint["chat_title"] = top["chat_title"]
                hint["chat"] = top["chat"]
                hint["others"] = [s["title"] for s in sugg[1:]]
                log(f"    正文里更接近的剧名是「{top['title']}」"
                    f"（{top['chat_title'] or top['chat']}）"
                    f"——如果是同一部，把条目名改成它；不是就自己填频道")
        return ""
    best = buckets[best_id]
    item["telegram_chat"] = best["chat"]
    item["tg_chat_id"] = int(best_id)
    item["telegram_chat_title"] = best["chat_title"]
    extra = len(buckets) - 1
    log(f"    认出来了：「{best['chat_title']}」里有「{best['title']}」{len(best['eps'])} 集"
        f"（到第 {max(best['eps'])} 集），已把频道填成 {best['chat']}"
        + (f"（另有 {extra} 个会话也有相近的，按最像的锁定）" if extra > 0 else ""))
    return str(best["chat"])


def _check_telegram_search(item: dict, cfg: dict, log: Callable, chat: str,
                           title: str) -> Optional[CheckResult]:
    """用频道搜索找这部剧。返回 None 表示搜索用不了，让调用方退回整段导出。"""
    limit = int(cfg["settings"].get("telegram_search_limit") or 100)
    limit = max(10, min(100, limit))
    seconds = int(cfg["settings"].get("telegram_search_timeout") or 60)
    queries = _tg_queries(title)
    if not queries:
        return CheckResult(latest=0, note="条目上没写剧名，不知道要在频道里搜什么",
                           new_messages=[], title=item.get("name") or "")
    have = int(item.get("have_upto") or 0)

    # 按正文里的剧名分组：频道里有「…黄果版」这种名字相近的别的片子，
    # 混在一起会串剧；同一部剧的多次搜索则互补缺口（服务端每次返回的命中集合不完全一样）。
    groups: dict[str, dict[int, dict]] = {}
    last_err = ""
    total_hits = 0
    for i, q in enumerate(queries, 1):
        if i == 1:
            log(f"  频道里搜「{q}」…")
        elif i == 2:
            log(f"  全名一条没搜到，换「{q}」再搜（小编可能写了错字）…")
        else:
            log(f"  还是没有，换「{q}」再搜…")
        try:
            page = _tg_search(chat, q, cfg, limit, seconds)
        except Exception as exc:      # noqa: BLE001 - 只影响这一条
            last_err = str(exc)
            log(f"    {last_err}")
            if i == 1 and not total_hits:
                return CheckResult(error=last_err)
            break
        cid = page.get("chatId")
        if isinstance(cid, int) and cid:
            # tdl 的下载子命令要频道的数字 ID（写 t.me 名字会 panic），顺手记下来
            item["tg_chat_id"] = int(cid)
        page_hits = page.get("hits") or []
        total_hits += len(page_hits)
        if not page_hits:
            continue
        found, hit_title = _tg_parse_hits(page_hits, title)
        if not found:
            continue
        _tg_merge_eps(groups.setdefault(hit_title or title, {}), found)
        # 有像样的结果就收工。换关键词只为兜「小编写错字、全名一条都搜不到」，
        # 不是拿去找「更全的版本」——同一个频道里常常同时有完整版和切片推广版，
        # 谁集数多就抢谁，会把切片线当成这部剧的续集。
        if max(_tg_title_score(k, title) for k, v in groups.items() if v) >= 0.6:
            break

    # 多条线并存时只认剧名最像的那一条（相似度并列才比集数），绝不跨线合并
    mine: dict[int, dict] = {}
    title_hit = ""
    best_score = -1.0
    for key, eps in groups.items():
        if not eps:
            continue
        score = _tg_title_score(key, title)
        if score > best_score + 1e-9 or (
                abs(score - best_score) <= 1e-9 and max(eps) > (max(mine) if mine else 0)):
            mine, title_hit, best_score = eps, key, score

    if mine:
        raw_max = max(mine)
        dropped = _tg_drop_clips(mine, log)
        max_ep = max([raw_max, *mine]) if mine else raw_max
        fresh = [dict(mine[ep]) for ep in sorted(e for e in mine if e > have)]
        note = f"频道里「{title_hit or title}」到第 {max_ep} 集，本地第 {have} 集"
        if fresh:
            note += f"，待补 {len(fresh)} 集"
        elif max_ep > have:
            note += f"，但第 {have + 1} 集之后都下不了"
        elif max_ep < have:
            note += f"，本地领先 {have - max_ep} 集（频道只到第 {max_ep} 集）"
        else:
            note += "，已是最新"
        if dropped:
            note += (f"（第 {'、'.join(str(e) for e in dropped)} 集频道里只有几分钟的片段，"
                     f"先按片段跳过，要完整得另找源）")
        if mine and (not _tg_chain_ok(mine) or max_ep <= 1):
            # 集数表 1..N 有缺口，或者整个频道只见到第 1 集：别让「到第 1 集」看着像追齐了
            shown = sorted(mine)
            head = "、".join(str(e) for e in shown[:5]) + ("…" if len(shown) > 5 else "")
            if max_ep <= 1:
                note += "（频道里目前只见到第 1 集，后面的还没发）"
            else:
                note += f"（频道里第 1–{max_ep} 集不全，见到的只有第 {head} 集）"
        res = CheckResult(latest=max_ep, note=note, new_messages=fresh,
                          title=item.get("name") or "")
        res.latest_msg = max(int(mine[e]["id"]) for e in mine)
        return res

    if not total_hits:
        note = f"频道里搜「{queries[0]}」没搜到"
        if len(queries) > 1:
            note += f"（换 {len(queries)} 个关键词都没有）"
        if last_err:
            note += f"：{last_err}"
        res = CheckResult(latest=0, note=note, new_messages=[], title=item.get("name") or "")
        res.latest_msg = int(item.get("last_message_id") or 0)
        return res

    note = (f"频道里搜到 {total_hits} 条含关键词的消息，但认不出「{title}」的集数"
            f"（可能是别的剧，或者正文没写第几集）")
    res = CheckResult(latest=0, note=note, new_messages=[], title=item.get("name") or "")
    res.latest_msg = int(item.get("last_message_id") or 0)
    return res


def _tg_channels_for_item(item: dict, cfg: dict, log: Callable,
                          title: str) -> list[dict]:
    """条目没填频道时，拿到「这部剧的全部来源频道」并各自取回集数表。

    条目上已记过 `telegram_chats` 就逐个重新核实（频道会补集、也可能改名），
    没记过或一个都核实不到，就重新做一次「全局搜 → 逐频道核实」并把结果写回条目。
    """
    saved = [c for c in (item.get("telegram_chats") or [])
             if isinstance(c, dict) and str(c.get("chat") or "").strip()]
    if saved:
        log(f"  条目不限频道，已记 {len(saved)} 个来源频道，逐个核实集数…")
        chans = _tg_probe_channels(saved, title, cfg, log)
        if chans:
            item["telegram_chats"] = [{"chat": c["chat"], "chat_id": int(c["chat_id"] or 0),
                                       "title": c["title"]} for c in chans]
            return chans
        log("    之前记的频道都取不到集数了，重新在全部会话里找一遍…")
    chans = _tg_all_channels(title, cfg, log)
    if chans:
        item["telegram_chats"] = [{"chat": c["chat"], "chat_id": int(c["chat_id"] or 0),
                                   "title": c["title"]} for c in chans]
        item["tg_chat_id"] = int(chans[0]["chat_id"] or 0)
        log(f"  认定 {len(chans)} 个来源频道："
            + "、".join(f"{c['title']}({_tg_channel_span(c)})" for c in chans))
    return chans


# ---------------------------------------------------------------- 缺集清单（与统一搜索同源）
# P1（v1.15.13）：「缺集清单常驻可见」要的是一个**唯一口径**——点过检查/追更之后，
# 界面任何时候都能拿到最近一次统一搜索的结论，而不是只在日志里滚过去一行、
# 也不是让界面自己按水位另算一遍（那样日志和界面会给出两个数字）。
TG_COVERAGE: dict[str, dict] = {}


def remember_coverage(item: dict, coverage: dict) -> None:
    """把这次统一搜索的覆盖情况记在内存里（不落盘、不动 watchlist/library 结构）。"""
    if not coverage:
        return
    key = str(item.get("id") or item.get("name") or "").strip()
    if not key:
        return
    TG_COVERAGE[key] = {**coverage, "title": str(item.get("name") or ""),
                        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def tg_coverage_of(item: dict) -> dict:
    """取这条最近一次统一搜索的覆盖情况；没有就返回 {}（界面显示「还没检查过」）。"""
    key = str(item.get("id") or item.get("name") or "").strip()
    return dict(TG_COVERAGE.get(key) or {})


def tg_missing_list(eps: Iterable[int], upto: int) -> list[int]:
    """1..upto 里没见到的集号。纯函数：全仓只有这一处口径，别在别处再写一遍。"""
    have = {int(e) for e in eps}
    upto = int(upto or 0)
    if upto <= 0:
        return []
    return [n for n in range(1, upto + 1) if n not in have]


def _check_telegram_multi(item: dict, cfg: dict, log: Callable,
                          channels: list[dict], title: str) -> CheckResult:
    """不限频道时的检查：把多个频道的集数并成一张完整表，再算「待补哪几集」。"""
    have = int(item.get("have_upto") or 0)
    mine = _tg_merge_channel_eps(channels)
    if not mine:
        res = CheckResult(latest=0, note="全部来源频道里都没认出这部剧的集数",
                          new_messages=[], title=item.get("name") or "")
        res.latest_msg = int(item.get("last_message_id") or 0)
        return res

    raw_max = max(mine)
    dropped = _tg_drop_clips(mine, log)
    max_ep = max([raw_max, *mine]) if mine else raw_max
    fresh = [dict(mine[ep]) for ep in sorted(e for e in mine if e > have)]

    # P1（v1.15.13）：
    # 缺集清单就是这么算出来的，**只有这一处**——界面、日志、状态栏都读它，
    # 不再各自按水位/账本再算一遍（那样三个地方会给出三个数字）。
    missing = tg_missing_list(mine, max_ep)
    pending = [p for c in channels for p in (c.get("pending") or [])]

    coverage = "、".join(f"{c['title']} {_tg_channel_span(c)}" for c in channels)
    shown_title = str(channels[0].get("hit_title") or title)
    note = (f"{len(channels)} 个频道合并「{shown_title}」后到第 {max_ep} 集"
            f"（{coverage}），本地第 {have} 集")
    if fresh:
        note += f"，待补 {len(fresh)} 集"
    elif max_ep > have:
        note += f"，但第 {have + 1} 集之后都下不了"
    elif max_ep < have:
        note += f"，本地领先 {have - max_ep} 集（各频道都只到第 {max_ep} 集）"
    else:
        note += "，已是最新"
    if dropped:
        note += (f"（第 {'、'.join(str(e) for e in dropped)} 集各频道都只有几分钟的片段，"
                 f"先按片段跳过）")
    if missing and len(missing) <= 20:
        note += f"；缺集清单：第 {'、'.join(str(n) for n in missing)} 集（统一搜索里没有）"
    elif missing:
        note += (f"；缺集清单 {len(missing)} 集（第 "
                 f"{'、'.join(str(n) for n in missing[:12])}… 等）")
    if pending:
        note += (f"；{len(pending)} 条集号冲突挂「待人工」（正文与文件名读数不一致、"
                 f"按标题判不出，原成片不动）")
    if not _tg_chain_ok(mine) or max_ep <= 1:
        shown = sorted(mine)
        head = "、".join(str(e) for e in shown[:6]) + ("…" if len(shown) > 6 else "")
        if max_ep <= 1:
            note += "（所有频道里目前都只见到第 1 集，后面的还没发）"
        else:
            note += f"（合并后第 1–{max_ep} 集仍有缺口，见到的只有第 {head} 集）"
    res = CheckResult(latest=max_ep, note=note, new_messages=fresh,
                      title=item.get("name") or "",
                      pending_manual=pending, missing=missing,
                      coverage={"have": have, "latest": max_ep, "missing": missing,
                                "pending": len(pending),
                                "episodes": len(mine),
                                "channels": len(channels),
                                "source": "tgsearch"})
    res.latest_msg = max(int(mine[e]["id"]) for e in mine)
    remember_coverage(item, res.coverage)
    return res


def check_telegram(item: dict, cfg: dict, log: Callable,
                   progress: Optional[Callable] = None) -> CheckResult:
    """先搜再定位：用下载器自带的频道搜索按剧名让服务端筛，
    搜不到（或工具不在）才退回「整段导出最近若干条 + 本地筛」。"""
    chat = str(item.get("telegram_chat") or "").strip()
    title = str(item.get("name") or "").strip()
    if not chat:
        # 频道留空 = 不限频道：把提过这部剧的频道全搜一遍，按集数并成一条完整结果。
        # （不再是「先锁定某一个频道」，那样这个频道缺集就永远补不上。）
        if not tgsearch_exe(cfg).exists():
            # 没搜索工具时退回旧办法：找出一个频道，靠整段导出本地筛
            chat = _tg_locate_chat(item, cfg, log, title, hint={})
            if not chat:
                return CheckResult(
                    error="没填频道，全部会话里也没认出这部剧属于哪个频道"
                          "（编辑条目填个频道，或把剧名写全一点再检查）")
            return _check_telegram_scan(item, cfg, log, chat, title, progress)
        chans = _tg_channels_for_item(item, cfg, log, title)
        if not chans:
            # 一个频道都认不出来：留一条「正文里更像的剧名」的线索引导用户改名，
            # 别只丢一句「没认出」（v1.15.3 的这条体验要保住）
            hint: dict = {}
            found = _tg_locate_chat(item, cfg, log, title, hint=hint)
            if found:
                # 全局搜其实认出来了（只是没到并集门槛）：按单频道流程继续
                res = _check_telegram_search(item, cfg, log, found, title)
                if res is not None:
                    return res
                return _check_telegram_scan(item, cfg, log, found, title, progress)
            sugg = str(hint.get("suggest") or "")
            if sugg:
                where = str(hint.get("chat_title") or hint.get("chat") or "")
                by = f"（在 {where}）" if where else ""
                return CheckResult(
                    error="没填频道，没认出这部剧属于哪个频道"
                          f"；正文里更接近的剧名是「{sugg}」{by}"
                          "——如果是同一部就把条目名改成它，不是就自己填频道再检查")
            return CheckResult(
                error="没填频道，没认出这部剧属于哪个频道"
                      "（编辑条目填个频道，或把剧名写全一点再检查）")
        return _check_telegram_multi(item, cfg, log, chans, title)
    if tgsearch_exe(cfg).exists():
        res = _check_telegram_search(item, cfg, log, chat, title)
        if res is not None:
            return res
    else:
        log("  没找到频道搜索工具，退回整段导出（慢，且可能被限速）")
    return _check_telegram_scan(item, cfg, log, chat, title, progress)


# 本轮运行里已经搜过的 Telegram 条目：频道检查会先在后台并行搜完，
# 逐条处理时直接取结果，不重复搜（一次搜索 2–16 秒，重复搜就是白等）。
_TG_CHECK_MEM: dict[str, CheckResult] = {}


def _tg_check_cached(item: dict, cfg: dict, log: Optional[Callable] = None,
                     progress: Optional[Callable] = None) -> CheckResult:
    hit = _TG_CHECK_MEM.get(item["id"])
    if hit is not None:
        return hit
    res = check_telegram(item, cfg, log or (lambda _m: None), progress)
    _TG_CHECK_MEM[item["id"]] = res
    return res


def _check_telegram_scan(item: dict, cfg: dict, log: Callable, chat: str,
                         title: str,
                         progress: Optional[Callable] = None) -> CheckResult:
    if not chat:
        return CheckResult(error="没填频道，也没在全部会话里认出这部剧属于哪个频道")
    limit = int(cfg["settings"].get("telegram_limit") or 1000)
    if limit > 1200:
        # 实测：翻 3000 条会被 Telegram 限速，tdl 闷头等、界面看着就是卡死。1200 条够判最新集。
        limit = 1200
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    out = TMP_DIR / f"tg_{item['id']}.json"
    with contextlib.suppress(OSError):
        out.unlink()
    title = str(item.get("name") or "").strip()
    base = ["chat", "export", "-c", chat, "-T", "last", "-i", str(limit),
            "--raw", "--all", "--with-content", "-o", str(out)]

    def _export(args: list[str], seconds: int, what: str) -> Optional[str]:
        """跑一次导出，返回 None 表示成功，否则返回给人看的原因。
        翻页太多会被 Telegram 限速（FLOOD_WAIT），tdl 会闷头等、进度条一直转，
        看起来就像卡死，所以这里必须自己掐表，超时就把这条跳过、别拖住整轮。"""
        try:
            proc = run_tdl(args, cfg, timeout=seconds)
        except subprocess.TimeoutExpired:
            return f"{what}超过 {seconds} 秒没返回：多半被 Telegram 限速了，过一会儿再试"
        except Exception as exc:      # noqa: BLE001 - 任何异常都只影响这一条
            return f"{what}失败：{exc}"
        if proc.returncode != 0 or not out.exists():
            detail = (proc.stderr or proc.stdout or "").strip()[-300:]
            if "FLOOD_WAIT" in detail.upper():
                return f"Telegram 限流了（{detail[:80]}），过一会儿再检查"
            return f"{what}失败：{detail or '没有输出'}"
        return None

    log(f"  读频道最近 {limit} 条消息，找「{title}」…")
    err = _export(base, 150, "读取频道")
    if err:
        return CheckResult(error=err)
    data = read_json(out, {})
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list):
        return CheckResult(error="频道消息 JSON 格式不认识")
    # tdl 的下载子命令要求 JSON 顶层 id 是这个频道的数字 ID（写成 t.me 名字会 panic），
    # 顺手从这次的导出里记下来，下载时直接用。
    raw_id = data.get("id")
    if isinstance(raw_id, int):
        item["tg_chat_id"] = raw_id
    elif isinstance(raw_id, str) and raw_id.strip().isdigit():
        item["tg_chat_id"] = int(raw_id.strip())
    # 综合搬运号：一条发布 = 一个相册（封面图 + 若干视频），正文写「《剧名》EP3-7」「第2-6集」这类集数。
    # 文件名基本没用（`12月19日 (4)(7).mp4`、`纯纯修复_01.mp4` 都不是剧名和集数）。
    # 所以：正文认剧名和集数区间，相册（raw.GroupedID 相同）里的视频按顺序对到集数上。
    videos: list[dict] = []
    videos_by_group: dict[int, list[dict]] = {}
    for msg in messages:
        try:
            mid = int(msg.get("id"))
        except (TypeError, ValueError):
            continue
        filename = str(msg.get("file") or "")
        if Path(filename).suffix.lower() not in VIDEO_EXTS:
            continue
        rec = {"id": mid, "file": filename}
        videos.append(rec)
        gid = int(((msg.get("raw") or {}).get("GroupedID")) or 0)
        videos_by_group.setdefault(gid, []).append(rec)
    for grp in videos_by_group.values():
        grp.sort(key=lambda x: x["id"])
    videos.sort(key=lambda m: m["id"])

    have = int(item.get("have_upto") or 0)
    last_seen = int(item.get("last_message_id") or 0)
    latest_msg = videos[-1]["id"] if videos else last_seen

    _norm = _tg_norm

    want = _norm(item.get("name") or "")
    mine: dict[int, dict] = {}         # 集数 -> {"id","file","ep"}
    title_hit = ""
    if want:
        for msg in messages:
            text = str(msg.get("text") or "")
            if not text:
                continue
            tm = re.search(r"《\s*([^》]{1,80}?)\s*》", text)
            # 有的号把两种写法写在一起：「《金麟岂是池中物/金鳞岂是池中物》」
            cands = [p.strip() for p in re.split(r"[/|｜、,，]", tm.group(1))] if tm else []
            cand = next((c for c in cands if _tg_same(_norm(c), want)), cands[0] if cands else "")
            ok = any(_tg_same(_norm(c), want) for c in cands)
            if not ok:
                # 有的书名号里带空格、有的干脆不写书名号：正文里出现完整剧名也算
                ok = len(want) >= 4 and want in _norm(text)
            if not ok:
                continue
            start, end = _tg_ep_range(text)
            if not start:
                continue
            self_file = str(msg.get("file") or "")
            if Path(self_file).suffix.lower() in VIDEO_EXTS:
                grp = [{"id": int(msg["id"]), "file": self_file}]
            else:
                gid = int(((msg.get("raw") or {}).get("GroupedID")) or 0)
                grp = videos_by_group.get(gid) or []
            if not grp:
                continue
            title_hit = cand or title_hit
            for i, v in enumerate(grp):
                ep = start + i
                if end and ep > end:
                    break
                cur = mine.get(ep)
                if cur is None or int(v["id"]) > int(cur["id"]):
                    mine[ep] = {"id": int(v["id"]), "file": str(v["file"]), "ep": ep}

    if mine:
        max_ep = max(mine)
        fresh: list[dict] = [dict(mine[ep]) for ep in sorted(e for e in mine if e > have)]
        note = f"频道里「{title_hit or item.get('name')}」到第 {max_ep} 集，本地第 {have} 集"
        if max_ep > have:
            note += f"，待补 {max_ep - have} 集"
        elif max_ep < have:
            note += f"，本地领先 {have - max_ep} 集（频道只到第 {max_ep} 集）"
        else:
            note += "，已是最新"
        res = CheckResult(latest=max_ep, note=note, new_messages=fresh,
                          title=item["name"])
        res.latest_msg = max([latest_msg, *(v["id"] for v in mine.values())])
        return res

    # 认不出这部剧的集数：绝不能把整频道的视频当成它的新集（会一口气下几百个别人的片子）
    note = f"频道最近 {len(videos)} 个视频，没找到「{item.get('name')}」的集数标记"
    if not any(str(m.get("text") or "").strip() for m in messages):
        note += "（这条频道的消息没有正文，认不出集数）"
    res = CheckResult(latest=0, note=note, new_messages=[], title=item["name"])
    res.latest_msg = latest_msg
    return res


def _tg_locate(item: dict, cfg: dict, entry: dict, log: Callable) -> Optional[dict]:
    """搜索只会命中「带正文的那条」（基本都是封面图）。频道把封面图和视频放在同一个相册里，
    raw.GroupedID 相同 → 按相册精确配对，不靠位置猜，避免又下成隔壁别的剧。"""
    mid = int(entry.get("id") or 0)
    ep = int(entry.get("ep") or 0)
    if not mid:
        return None
    span = int(cfg["settings"].get("telegram_near_span") or 8)
    lo, hi = max(1, mid - span), mid + span
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    out = TMP_DIR / f"tg_nb_{item['id']}_{mid}.json"
    with contextlib.suppress(OSError):
        out.unlink()
    try:
        # 一集可能来自不同频道（不限频道时），导出要按这一集自己的频道来
        chan = str(entry.get("chat") or item.get("telegram_chat") or "")
        proc = run_tdl(["chat", "export", "-c", chan, "-T", "id",
                        "-i", f"{lo},{hi}", "--raw", "--all", "--with-content",
                        "-o", str(out)], cfg, timeout=60)
    except subprocess.TimeoutExpired:
        log(f"    第 {ep} 集：取附近消息超时")
        return None
    if proc.returncode != 0 or not out.exists():
        log(f"    第 {ep} 集：没取到附近消息")
        return None
    data = read_json(out, {})
    msgs = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(msgs, list):
        return None
    msgs = sorted(msgs, key=lambda m: int(m.get("id") or 0))
    src = {int(m.get("id") or 0): m for m in msgs}.get(mid)
    if src is None:
        return None
    f0 = str(src.get("file") or "")
    if Path(f0).suffix.lower() in VIDEO_EXTS:   # 有些剧正文直接挂在视频上
        return {"id": mid, "file": f0, "ep": ep}
    gid = int(((src.get("raw") or {}).get("GroupedID")) or 0)
    if not gid:
        log(f"    第 {ep} 集：这条没挂视频，也不在相册里")
        return None
    for m in msgs:
        if int(((m.get("raw") or {}).get("GroupedID")) or 0) != gid:
            continue
        f = str(m.get("file") or "")
        if Path(f).suffix.lower() in VIDEO_EXTS:
            log(f"    第 {ep} 集 → 相册里的 {f}")
            return {"id": int(m.get("id")), "file": f, "ep": ep}
    log(f"    第 {ep} 集的相册里只有图、没有视频")
    return None


def _tg_duration(path: Path, cfg: dict) -> float:
    """读视频时长（秒）。读不出来返回 0——校验「下到的是不是切片/半截」用。"""
    try:
        _, ffprobe = ffmpeg_paths(cfg)
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text = (proc.stdout or "").strip()
        return float(text.splitlines()[0]) if text else 0.0
    except Exception:       # noqa: BLE001 - 探测失败不该挡住下载
        return 0.0


def _tg_dur_ok(want: float, got: float, tol: float = 0.10) -> bool:
    """下载到的时长跟频道里那条的时长对不对得上（容差 10%）。
    对不上说明下错了东西：频道里同一集常同时有完整正片和几分钟的切片推广。"""
    if not want or not got:
        return True
    return want * (1 - tol) <= got <= want * (1 + tol)


def download_telegram(item: dict, targets: list[dict], cfg: dict,
                      log: Callable, progress: Optional[Callable] = None) -> list[Path]:
    if not targets:
        return []
    settings = cfg["settings"]
    material_dir = Path(item.get("material_dir") or settings["material_dir"])
    material_dir.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    name = safe_name(item["name"])
    template = f"{name}-{{{{ .MessageID }}}}_{{{{ filenamify .FileName }}}}"

    # 一集到底在哪个频道，由检查阶段记在 m["chat"] 上（不限频道时一部剧的集分散在几个频道）。
    # tdl 一条命令只能对应一个频道的数字 ID，所以按频道分组各跑一次；每组下到自己的
    # 暂存目录，再按集数收进素材目录——**不同频道的消息 ID 会撞号**，混在一个目录里
    # 会把 A 频道的第 1 集当成 B 频道的第 1 集，直接串集。
    chat_ids = {str(c.get("chat") or ""): int(c.get("chat_id") or 0)
                for c in (item.get("telegram_chats") or []) if isinstance(c, dict)}
    groups: dict[str, list[dict]] = {}
    for m in targets:
        key = str(m.get("chat") or item.get("telegram_chat") or "").strip()
        groups.setdefault(key, []).append(m)
    fallback_id = item.get("tg_chat_id")
    log(f"  下载 {len(targets)} 个新视频（来自 {len(groups)} 个频道）…")
    # tdl 的 -l/--limit 是「同时下载几个文件」（默认只有 2）。之前没传，
    # 于是一个频道的 6 集还是两两往下走；现在按设置显式给值。
    try:
        tasks = int(settings.get("telegram_download_tasks") or 0)
    except (TypeError, ValueError):
        tasks = 0
    if tasks <= 0:
        tasks = 4
    tasks = max(1, min(8, tasks))

    downloaded: list[Path] = []
    ep_of_file: dict[str, int] = {}
    done = 0
    total = len(targets)
    # 进度只许往前走：按频道分组下载时，「这一组下完了 → 核对已落盘」的回报点会
    # 落在下一组开跑之前，直接按各自区间算会出现条子往回缩一格。统一在这里夹一次。
    top = [0.0]

    def _report(frac: float, text: str = "") -> None:
        if not progress:
            return
        frac = max(top[0], min(1.0, float(frac)))
        top[0] = frac
        progress(frac, text)

    for gi, (chat, group) in enumerate(groups.items(), 1):
        chat_id = chat_ids.get(chat) or (fallback_id if len(groups) == 1 else 0)
        if not (isinstance(chat_id, int) and chat_id):
            raise RuntimeError(f"频道 {chat or '(未填)'} 没有数字 ID，先跑一次「只检查」再来")
        subset = TMP_DIR / f"tg_new_{item['id']}_{gi}.json"
        write_json(subset, {"messages": [{"id": int(m["id"]),
                                          "type": m.get("type") or "message",
                                          "file": m.get("file") or ""} for m in group],
                            "id": int(chat_id)})
        stage = material_dir / f".tg_stage_{item['id']}_{gi}"
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True, exist_ok=True)
        # 一个频道占整条进度条的一段：段内按「已落盘字节 / 这组预计总字节」走，
        # 组与组之间再往前挪一段。预计总字节来自检查阶段认出的每条消息大小。
        base = 0.05 + 0.85 * (gi - 1) / max(1, len(groups))
        span = 0.85 / max(1, len(groups))
        expected = sum(int(m.get("size") or 0) for m in group)
        last_logged = [-1]

        def _tick(gi: int = gi, group: list = group, base: float = base,
                  span: float = span, expected: int = expected) -> None:
            got, landed = dir_usage(stage)
            if expected > 0:
                frac = min(0.98, got / expected)
                txt = (f"下载中（第 {gi}/{len(groups)} 个频道）："
                       f"{human_size(got)} / 约 {human_size(expected)}"
                       f"，{landed}/{len(group)} 个文件")
            else:
                frac = min(0.98, landed / max(1, len(group)))
                txt = (f"下载中（第 {gi}/{len(groups)} 个频道）："
                       f"{landed}/{len(group)} 个文件，{human_size(got)}")
            if progress:
                _report(base + span * frac, txt)
            # 日志每 10% 留一条：没有 progress.json 时界面靠日志兜底也能看出在动
            bucket = int(frac * 10)
            if bucket > last_logged[0]:
                last_logged[0] = bucket
                log(f"    {txt}")

        if progress:
            _report(base, f"正在下载（第 {gi}/{len(groups)} 个频道，共 {len(group)} 集，"
                          f"同时 {min(tasks, len(group))} 集）")
        log(f"  {chat or '(未填)'}：{len(group)} 集，tdl 同时下 {min(tasks, len(group))} 集")
        dl_args = ["download", "-f", str(subset), "-d", str(stage),
                   "--template", template, "--skip-same", "-i", "mp4,mkv,mov,m4v,ts,webm",
                   "-l", str(min(tasks, len(group)))]
        proc = run_tdl_polled(dl_args, cfg, timeout=3600, on_tick=_tick)
        if proc.returncode != 0:
            # 失败就地重试一次：多半是 FLOOD_WAIT 或单条超时
            log("  第一次没下成功，原地再试一次…")
            proc = run_tdl_polled(dl_args, cfg, timeout=3600, on_tick=_tick)
        if proc.returncode != 0:
            raw = (proc.stderr or proc.stdout or "").strip()
            line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
            if line.lower().startswith("panic:"):
                line = line[6:].strip()
            raise RuntimeError(f"tdl 下载失败（{chat or '频道'}）：{line[:180] or '未知错误'}")
        # tdl 的模板以消息 ID 开头，按 ID 找到**这个频道**刚落盘的成品
        by_id: dict[int, Path] = {}
        for path in stage.iterdir():
            if not path.is_file() or path.suffix.lower() not in VIDEO_EXTS:
                continue
            mm = re.match(rf"^{re.escape(name)}-(\d+)_", path.name)
            if mm:
                by_id[int(mm.group(1))] = path
        for target in sorted(group, key=lambda m: int(m["id"])):
            mid = int(target["id"])
            ep = int(target.get("ep") or 0)
            done += 1
            if progress:
                _report(0.05 + 0.9 * done / max(1, total), f"已核对 {done}/{total} 集")
            path = by_id.get(mid)
            if not path or path.stat().st_size <= 1024 * 1024:
                log(f"    第 {ep or '?'} 集没落到文件（{chat or '频道'}），这集留到下次")
                continue
            want = int(target.get("dur") or 0)
            got = _tg_duration(path, cfg)
            if not _tg_dur_ok(want, got):
                log(f"    第 {ep or '?'} 集下到的只有 {got:.0f} 秒，"
                    f"频道里这条是 {want} 秒，判为切片或没下完整，已丢弃")
                with contextlib.suppress(OSError):
                    path.unlink()
                continue
            if want and not got:
                log(f"    第 {ep or '?'} 集读不出时长（{human_size(path.stat().st_size)}），先当正常")
            final = material_dir / path.name
            if final.exists():
                # 另一个频道早先下过同一条消息 ID 的同名文件：加频道序号，别覆盖
                final = material_dir / f"{path.stem}_c{gi}{path.suffix}"
            try:
                shutil.move(str(path), str(final))
            except OSError as exc:      # noqa: BLE001 - 单个文件挪不动不该毁掉整轮
                log(f"    第 {ep or '?'} 集挪进素材目录失败：{exc}")
                continue
            downloaded.append(final)
            ep_of_file[str(final)] = ep
        with contextlib.suppress(OSError):
            shutil.rmtree(stage, ignore_errors=True)
            subset.unlink()

    log(f"  已下载并核对 {len(downloaded)}/{total} 个文件")
    # 文件名里带的是消息 ID，不同频道会撞号；把「文件→集数」直接交给调用方定名，
    # 不再靠消息 ID 反查集数。
    item["_tg_last_files"] = [[str(p), int(ep_of_file.get(str(p), 0))] for p in downloaded]
    if progress:
        _report(1.0, "下载完成")
    return downloaded


# --------------------------------------------------------------------------
# 增量合并（复用 VideoMerger 的 merge_core 全流程）
# --------------------------------------------------------------------------
def ffmpeg_paths(cfg: dict) -> tuple[str, str]:
    settings = cfg["settings"]
    ffmpeg = str(settings.get("ffmpeg") or "")
    ffprobe = str(settings.get("ffprobe") or "")
    if not Path(ffmpeg).exists():
        core = merge_core()
        found = core.find_binary("ffmpeg", ffmpeg or None)
        if not found or not Path(found).exists():
            raise RuntimeError("找不到 ffmpeg，请先在设置里指定路径")
        ffmpeg = found
    if not Path(ffprobe).exists():
        core = merge_core()
        found = core.find_binary("ffprobe", ffprobe or None)
        if not found:
            candidate = Path(ffmpeg).with_name("ffprobe.exe")
            if candidate.exists():
                found = str(candidate)
        if not found or not Path(found).exists():
            raise RuntimeError("找不到 ffprobe，请先在设置里指定路径")
        ffprobe = found
    return ffmpeg, ffprobe


def _series_paths(core, sources: list) -> list[str]:
    """给 `build_series_parts` 用的路径列表：先把 P5 加的 `_1`/`_2` 唯一名后缀剥掉。

    不剥的话，「测试剧1-3_1.mp4」会被解析成另一部剧（"测试剧2-4"），
    下一次合并的集数区间就错位了——这是 P5 的冲突改名与旧的命名解析撞在一起。
    只在"剥掉后缀后确实能解析出集数"时才换名字，正常剧名不受影响。
    """
    out: list[str] = []
    for path in sources:
        p = Path(str(path))
        stem = p.stem
        if re.search(r"_\d{1,3}$", stem):
            stripped = re.sub(r"_\d{1,3}$", "", stem)
            parsed = None
            with contextlib.suppress(Exception):
                parsed = core.parse_episode_number(stripped)
            if stripped and parsed is not None and getattr(parsed, "number", None) is not None:
                out.append(str(p.with_name(stripped + p.suffix)))
                continue
        out.append(str(p))
    return out


def _episode_span(core, sources: list, new_files: list, item: dict) -> str:
    """合并前先估一个「第几集–第几集」，只给命名模板的 `{episodes}` 用。

    真正的起止集仍在合并结束后由 `build_series_parts` 定稿；这里算的是
    "旧成片区间 + 新集"，模板里的集数区间足够用，且不会因为要改名而多跑一遍探测。
    """
    try:
        parts = core.build_series_parts(_series_paths(core, sources))
        if parts and parts[1]:
            m = re.match(r"(\d+)\s*-\s*(\d+)", str(parts[1]))
            if m:
                return f"{m.group(1)}-{m.group(2)}"
    except Exception:  # noqa: BLE001
        pass
    start = int(item.get("have_upto") or 0) + 1
    end = start
    for path in new_files:
        with contextlib.suppress(Exception):
            info = core.parse_episode_number(Path(path).stem)
            if info.number is not None:
                end = max(end, int(info.number))
    return f"{start}-{max(start, end)}"


def _resolve_stem(item: dict, template: str, fallback: str, episodes: str) -> tuple[str, str]:
    """P5 / T5.2：按模板出名字；模板为空、写错、或渲染为空都安全回落到 `fallback`。

    模板写错时不抛异常打断追更——名字错了可以下次改，片子没合并才是大事。
    """
    naming = _naming_mod()
    if naming is None or not str(template or "").strip():
        return safe_name(fallback), "fallback"
    source_id = str(item.get("source_id") or "")
    src_label = SRC_LABELS.get(source_id, source_id)
    merged = item.get("merged_file")
    ctx = naming.build_context(
        title=str(item.get("name") or ""),
        source=src_label,
        filename=Path(str(merged)).stem if merged else "",
        episodes=episodes,
    )
    try:
        return naming.build_stem(template, ctx, fallback=fallback)
    except naming.NamingError:
        return safe_name(fallback), "fallback"


def _same_as_merged(target: Path, item: dict) -> bool:
    merged = item.get("merged_file")
    if not merged:
        return False
    return os.path.normcase(os.path.abspath(str(target))) == \
        os.path.normcase(os.path.abspath(str(merged)))


def _pick_final_path(target: Path, old_file, item: dict, log: Callable) -> tuple[Path, bool]:
    """P5 / T5.3：目标已存在时决定「原地覆盖」还是「换唯一名」。

    允许覆盖的只有三种：目标就是旧成片本身、目标在受管清单里、目标是清单里
    记着的那条成片。其余一律当用户的文件，改成 `_1`，绝不覆盖。
    """
    if not target.exists():
        return target, False
    paths = _paths_mod()
    if old_file and Path(old_file).exists() and (
            paths.same_file(target, old_file) if paths is not None
            else target.samefile(old_file)):
        return target, True
    managed = _managed_mod()
    if managed is not None and (managed.is_managed(target) or _same_as_merged(target, item)):
        return target, True
    unique = (paths.unique_path(target) if paths is not None
              else target.with_name(f"{target.stem}_1{target.suffix}"))
    log(f"  目标 {target.name} 已存在且不是本程序的成片，改写到 {unique.name}（不覆盖）")
    return unique, False


def merge_incremental(old_file: Optional[Path], new_files: list[Path], item: dict,
                      cfg: dict, log: Callable,
                      progress: Optional[Callable] = None,
                      naming_template: str = "") -> tuple[Path, int, int]:
    """把旧成片与新集合并成一个新成片。

    返回 (新成片路径, 起始集, 结束集)。新成片先写临时文件，自检通过后才替换，
    失败时旧成片与素材都原样保留。
    """
    core = merge_core()
    ffmpeg, ffprobe = ffmpeg_paths(cfg)
    settings = cfg["settings"]
    sources = ([old_file] if old_file and old_file.exists() else []) + list(new_files)
    if len(sources) < 2 and old_file is None:
        raise RuntimeError("没有可合并的素材")
    if not sources:
        raise RuntimeError("没有可合并的素材")

    output_dir = Path(item.get("output_dir") or (old_file.parent if old_file else settings["library_dir"]))
    output_dir.mkdir(parents=True, exist_ok=True)

    log("  读取素材信息…")
    infos = []
    for index, path in enumerate(sources):
        # 旧成片是以前自检过的成品，只做普通探测；新集统计真实帧数，防止半截文件
        count = index > 0 or old_file is None
        infos.append(core.probe(str(path), ffprobe, count_packets=count))
        info = infos[-1]
        log(f"    {path.name}：{info.width}x{info.height} · {info.video_codec} · "
            f"{human_duration(info.video_duration or info.duration)} · {human_size(path.stat().st_size)}")

    total_size = sum(p.stat().st_size for p in sources if p.exists())
    free = shutil.disk_usage(str(output_dir)).free
    if free < total_size * 1.05:
        raise RuntimeError(f"目标磁盘空间不足：约需 {human_size(total_size * 1.05)}，可用 {human_size(free)}")

    base_spec = core.select_base_spec(infos, unify_canvas=True, canvas_ratio="auto")
    size_label = (f"{base_spec.get('width')}x{base_spec.get('height')}"
                  if base_spec.get("width") else "保持原尺寸")
    log(f"  统一规格：{base_spec.get('codec')} / {size_label} / {base_spec.get('fps')}fps")

    temps: list[str] = []
    list_path = core.make_temp_path(".txt")
    temps.append(list_path)
    log_path = core.make_temp_path(".log")
    temps.append(log_path)
    cancel_event = threading.Event()

    def on_progress(fraction: float, text: str) -> None:
        if progress:
            progress(max(0.0, min(1.0, fraction)), text)

    try:
        paths = [str(p) for p in sources]
        current_infos = list(infos)
        if base_spec.get("force_all") or any(core.needs_reencode(i, base_spec)[0] for i in infos):
            log("  有素材规格不一致，正在逐段统一（合规段保持原始码流）…")
            paths, current_infos, workdir, _indices, note = core.prepare_selective(
                paths, current_infos, ffmpeg, ffprobe, base_spec,
                crf=int(settings.get("crf") or 16),
                preset=str(settings.get("preset") or "medium"),
                use_nvenc=bool(settings.get("use_nvenc", True)),
                on_log=lambda text: log("  " + str(text)),
                scale_mode="canvas", cancel_event=cancel_event,
            )
            if workdir:
                temps.append(workdir)
            log("  " + note)

        paths, current_infos, tb_dir, changed = core.normalize_timescales(
            paths, current_infos, ffmpeg, ffprobe, cancel_event=cancel_event,
        )
        if tb_dir:
            temps.append(tb_dir)
            log(f"  已无损统一 {changed} 个片段的时间基")

        durations = [i.video_duration or i.duration for i in current_infos]
        core.write_concat_list(paths, list_path, durations, current_infos)
        expected = core.expected_output_duration(current_infos)
        expected_audio = (core.expected_output_duration(current_infos, audio=True)
                          if all(i.audio_codec for i in current_infos) else 0.0)
        frames = sum(i.real_frames for i in current_infos)

        # P5 / T5.2：名字优先用规则里的模板；模板没设或写坏了才回落旧逻辑
        fallback_stem = core.build_series_name([str(p) for p in sources]) or \
            f"{safe_name(item['name'])}1-{int(item.get('have_upto') or 0) + len(new_files)}"
        _span = _episode_span(core, sources, new_files, item)
        stem, name_note = _resolve_stem(item, naming_template, fallback_stem, _span)
        if name_note == "template":
            log(f"  命名：按模板得到 {stem}")
        final_path = output_dir / f"{safe_name(stem)}.mp4"
        # P5 / T5.3：目标已存在时只允许覆盖"本程序自己的"文件，其余自动改名
        final_path, overwrite_ok = _pick_final_path(final_path, old_file, item, log)
        if overwrite_ok:
            log(f"  将原地更新成片 {final_path.name}")
        building = final_path.with_name(f".{final_path.stem}.building.mp4")
        with contextlib.suppress(OSError):
            building.unlink()
        temps.append(str(building))

        if core.audio_params_match(current_infos):
            cmd = core.build_copy_cmd(str(building), ffmpeg, list_path)
            log("  音视频参数一致：全流复制合并（最快路径）")
        else:
            cmd = core.build_lossless_cmd(paths, str(building), ffmpeg, list_path, current_infos)
            log("  音频参数不一致：视频流复制，音频统一重编码")
        log(f"  开始合并 {len(sources)} 个片段，预计 {human_duration(expected)}…")

        ok, message = core.run_merge(cmd, expected, log_path, on_progress, cancel_event)
        if not ok:
            raise RuntimeError(f"合并失败：{message}")
        core.wait_file_ready(str(building))

        gaps = core.collect_source_gaps(current_infos)
        good, verify = core.verify_output(
            str(building), ffprobe, expected, frames,
            expected_audio_duration=expected_audio, source_gaps=gaps,
        )
        if not good:
            raise RuntimeError(f"成片自检未通过：{verify}")
        log("  " + verify)

        # P5 / T5.1：再走一遍通用校验（存在/非零/可读/时长）。
        # `verify_output` 比的是帧数与空隙，这里比的是"这个文件本身完整"，
        # 两道都过才算成片合格；任何一道不过都不往下走，旧片原样保留。
        check = _verify_output_file(building, cfg, log, expected_duration=expected)
        if not check.get("ok"):
            raise RuntimeError(f"成片校验未通过：{check.get('detail') or check.get('status')}")

        chapters = core.build_chapter_list(current_infos, [str(p) for p in sources])
        if len(chapters) >= 2:
            with contextlib.suppress(Exception):
                if core.write_mp4_chapters(str(building), chapters):
                    log(f"  已写入 {len(chapters)} 个章节")

        # 不先删旧片：os.replace 在 NTFS 上本身就是原子覆盖。
        # 先 unlink 会开出「旧片已删、新片未落位」的丢片窗口——此刻崩溃/断电，
        # 整部剧的成片就没了（building 随后还会被 finally 清掉）。
        # 若目标被播放器占用导致替换失败，异常直接抛出、旧片原样保留。
        #
        # P4：替换前先在库里记一笔「要换哪个文件」，替换完再标完成。
        # 崩在替换那一瞬间，下次启动就能靠这条记录 + 磁盘实况判断到底换没换成。
        _rec, _tid = _rec_task(item)
        _op = None
        if _rec is not None and _tid:
            _size = None
            with contextlib.suppress(Exception):
                _size = building.stat().st_size
            with contextlib.suppress(Exception):
                _op = _rec.begin_fileop(
                    _tid, "replace", source_path=str(building),
                    target_path=str(final_path), temp_path=str(building),
                    expected_bytes=_size)
        try:
            move_mode = _move_into_place(building, final_path)
        except Exception as exc:  # noqa: BLE001
            if _rec is not None and _op:
                with contextlib.suppress(Exception):
                    _rec.update_fileop(_op, "FAILED",
                                       error_message=f"{type(exc).__name__}: {exc}")
            raise
        if _rec is not None and _op:
            with contextlib.suppress(Exception):
                _rec.update_fileop(_op, "TARGET_VERIFIED")
                _rec.update_fileop(_op, "COMPLETED")
        if move_mode == "copy":
            log("  源与目标不在同一块盘：已复制并核对字节，再删除临时文件")

        # P5 / T5.1：落位后再校验一次并写进索引库（落位前后内容可能不同：
        # 跨盘复制、或替换时有别的进程动过目标）。失败只记录，不回滚——
        # 此刻旧片已经被替换，回滚反而更危险，交给「需要人工处理」提示人看。
        placed = _verify_output_file(final_path, cfg, log, require_duration=True)
        _record_verify(final_path, placed, item)
        if not placed.get("ok"):
            with contextlib.suppress(Exception):
                log(f"  ⚠ 落位后的成片校验没过：{placed.get('detail')}")

        core_parts = core.build_series_parts(_series_paths(core, sources))
        start = item.get("have_upto") or 0
        end = start
        for path in new_files:
            no = new_episode_no(path, item)
            if no:
                end = max(end, int(no))
        if core_parts[1]:
            m = re.match(r"(\d+)\s*-\s*(\d+)", core_parts[1])
            if m:
                start, end = int(m.group(1)), int(m.group(2))
        # 兜底：成片名里的「1-N」就是这部片子实际几集。素材名认错集号时（剧名带「第3期」），
        # 绝不能让 have_upto 比盘上真集数还大，否则下次检查就报「本地领先 1 集」。
        span = merged_file_span({"name": item.get("name"), "merged_file": str(final_path)})
        if span:
            if int(end) != span:
                log(f"  ⚠ 集号对不上：记录算到第 {int(end)} 集，成片名是 1-{span}，按成片名记 {span} 集")
            start, end = 1, span

        # 集级账本：这一刻手里有每段的真实时长，是唯一能把"缺哪一集"记准的时机。
        # 旧成片有账本就沿用（只补新集），没有就按集数均分占位（标 estimate，不当真）。
        with contextlib.suppress(Exception):
            from engine import episodes as ep_engine
            by_old = bool(old_file is not None and old_file.exists())
            have = int(item.get("have_upto") or 0)
            segments: list[dict] = []
            if by_old:
                old_rows = ep_engine.load(str(item.get("id") or ""))
                if old_rows:
                    segments.extend(old_rows)
                elif have > 0 and durations:
                    each_old = float(durations[0]) / have
                    for no in range(1, have + 1):
                        segments.append({"episode_no": no, "duration": round(each_old, 3),
                                         "source": "estimate", "verified": 0,
                                         "note": "旧成片按集数均分"})
            for idx, path in enumerate(new_files):
                no = new_episode_no(path, item)
                if not no:
                    continue
                pos = (1 if by_old else 0) + idx
                if pos >= len(current_infos):
                    break
                dur = current_infos[pos].video_duration or current_infos[pos].duration
                segments = [s for s in segments if int(s["episode_no"]) != int(no)]
                segments.append({"episode_no": int(no), "duration": dur,
                                 "source": "merge", "verified": 1})
            if segments and item.get("id"):
                ordered = sorted(segments, key=lambda s: int(s["episode_no"]))
                if span and len(ordered) == span:
                    want = list(range(1, span + 1))
                    if [int(s["episode_no"]) for s in ordered] != want:
                        for index, seg in enumerate(ordered, 1):
                            seg["episode_no"] = index
                        log(f"  集号按合并顺序校正为 1-{span}（与成片名对齐）")
                rows = ep_engine.rows_from_segments(final_path, ordered)
                wrote = ep_engine.write(str(item["id"]), rows)
                log(f"  集级账本：记下 {wrote} 集（可用于定位缺集）")
        return final_path, int(start), int(end)
    finally:
        for temp in temps:
            with contextlib.suppress(Exception):
                if os.path.isdir(temp):
                    shutil.rmtree(temp, ignore_errors=True)
                elif os.path.exists(temp):
                    os.remove(temp)


# --------------------------------------------------------------------------
# 单条目执行
# --------------------------------------------------------------------------
def item_output_dir(item: dict, cfg: dict) -> Path:
    if item.get("output_dir"):
        return Path(item["output_dir"])
    if item.get("merged_file"):
        return Path(item["merged_file"]).parent
    return Path(cfg["settings"]["library_dir"])


def cleanup_downloaded(paths: Iterable[Path], item: dict, cfg: dict, log: Callable) -> None:
    if not cfg["settings"].get("delete_sources", True):
        log("  已按设置保留本次下载的素材")
        return
    for path in paths:
        if not path.exists():
            continue
        # 只删本次明确合并进去的文件，绝不按通配符清理目录
        _drop_old_files([path], cfg, log, "素材")


# --------------------------------------------------------------------------
# 垃圾回收：追更自己产生的东西不进回收站，临时件每轮自动清
# --------------------------------------------------------------------------
def delete_forever(paths: Iterable[Path], log: Optional[Callable] = None) -> tuple[int, int]:
    """直接永久删除（不进回收站）。返回 (删掉几个, 有几个没删掉)。

    只认调用方给的具体路径，绝不按通配符扫目录。删不掉的（被播放器占着、没权限）
    退回回收站，免得文件既没删又白占地方。
    """
    done = failed = 0
    leftovers: list[str] = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            continue
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            done += 1
        except OSError:
            failed += 1
            leftovers.append(str(path))
    if leftovers:
        with contextlib.suppress(Exception):
            merge_core().delete_files_to_recycle_bin(leftovers)
        if log:
            log(f"  {len(leftovers)} 个文件删不掉（可能正被占用），已退回回收站")
    return done, failed


def _trash_mode(cfg: dict) -> str:
    return str(cfg["settings"].get("trash_mode") or "delete").strip().lower()


def _drop_old_files(paths: Iterable[Path], cfg: dict, log: Callable, what: str) -> None:
    """按设置处理追更自己产生的旧文件：默认直接删，只有配成 recycle 才进回收站。"""
    todo = [Path(p) for p in paths if Path(p).exists()]
    if not todo:
        return
    names = "、".join(p.name for p in todo[:2]) + (f" 等 {len(todo)} 个" if len(todo) > 1 else "")
    if _trash_mode(cfg) == "recycle":
        with contextlib.suppress(Exception):
            merge_core().delete_files_to_recycle_bin([str(p) for p in todo])
        log(f"  旧{what}已移入回收站：{names}")
        return
    done, _failed = delete_forever(todo, log)
    if done:
        log(f"  旧{what}已删除：{names}（不进回收站）")


def _old_movie_really_superseded(old_file: Path, final_path: Path) -> tuple[bool, str]:
    """旧成片能不能删：新成片必须真的在，且不比旧的短一截。

    合并成功、自检过了才走到这里，但仍然守一道：宁可把旧片留着让人自己删，
    也不能在新片有问题时把唯一的一份删掉。
    """
    try:
        if not final_path.exists():
            return False, "新成片不在"
        if final_path.resolve() == old_file.resolve():
            return False, "新旧同一个文件"
        new_size = final_path.stat().st_size
        old_size = old_file.stat().st_size
    except OSError as exc:
        return False, f"读不到大小（{exc.__class__.__name__}）"
    if new_size <= 0:
        return False, "新成片 0 字节"
    if old_size and new_size < old_size * 0.9:
        return False, f"新成片 {human_size(new_size)} 比旧片 {human_size(old_size)} 还小"
    return True, ""


def _dir_size(path: Path) -> int:
    total = 0
    with contextlib.suppress(OSError):
        for sub in path.rglob("*"):
            with contextlib.suppress(OSError):
                if sub.is_file():
                    total += sub.stat().st_size
    return total


# .work 里这些是开发脚本、截图和配置备份，垃圾回收不碰
_GC_KEEP_SUFFIX = {".py", ".png", ".bat", ".ps1", ".ico"}
_GC_KEEP_PREFIX = ("watchlist",)
# 这些开头的目录是下载/合并留下的缓存
_GC_DIR_PREFIX = ("hls_", "vmerge_", "tmp")


def _gc_seg_cache(root: Path, deadline: float) -> tuple[int, int]:
    """只清 segs 下「整集分片都超过时限」的目录。

    下载中的任务会不停写分片，目录里最新的 mtime 一直在动，所以不会被误清；
    只认 segs 自己的子目录，绝不按通配符去碰别处。
    """
    removed = freed = 0
    try:
        children = [p for p in root.glob("*") if p.is_dir()]
    except OSError:
        return 0, 0
    for child in children:
        try:
            newest = max((p.stat().st_mtime for p in child.glob("*")), default=None)
            newest = child.stat().st_mtime if newest is None else newest
        except OSError:
            continue
        if newest > deadline:
            continue
        size = _dir_size(child)
        shutil.rmtree(child, ignore_errors=True)
        if not child.exists():
            removed += 1
            freed += size
    with contextlib.suppress(OSError):
        if not any(root.iterdir()):
            root.rmdir()
    return removed, freed


_PARTIAL_SUFFIX = (".part", ".building.mp4", ".tmp", ".crdownload", ".download", ".partial")


def clean_partial_files(cfg: dict, log: Optional[Callable] = None,
                        dirs: Optional[list[str]] = None) -> dict:
    """手动停止后清掉"半截成片"：输出目录里的 `.part/.building.mp4/.tmp` 等。

    为什么要有这一步：`taskkill /T /F` 只会让进程停手，已经写了一半的临时文件还躺在
    成片旁边——下次打开媒体库/资源管理器会看到一个和成片同名的坏文件。这里只清这几类
    后缀，只在条目的 `output_dir` / `material_dir` 顶层动手（不递归进子目录，也不碰
    `.work\\segs` 断点分片——那是续传缓存，不是成片）。返回删了几个、回收多少字节。
    """
    targets: list[Path] = []
    if dirs:
        targets = [Path(d) for d in dirs]
    else:
        for it in cfg.get("items") or []:
            for key in ("output_dir", "material_dir"):
                val = str(it.get(key) or "").strip()
                if val:
                    targets.append(Path(val))
        mat = str((cfg.get("settings") or {}).get("material_dir") or "").strip()
        if mat:
            targets.append(Path(mat))
    seen: set[str] = set()
    removed = freed = 0
    for folder in targets:
        key = str(folder).lower()
        if key in seen or not folder.is_dir():
            continue
        seen.add(key)
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for path in entries:
            try:
                if not path.is_file():
                    continue
            except OSError:
                continue
            if not path.name.lower().endswith(_PARTIAL_SUFFIX):
                continue
            size = 0
            with contextlib.suppress(OSError):
                size = path.stat().st_size
            if delete_file_quiet(path):
                removed += 1
                freed += size
    if log and removed:
        log(f"  已清掉半截文件 {removed} 个（{human_size(freed)}）")
    return {"removed": removed, "freed": freed}


def gc_work_dir(cfg: dict, log: Optional[Callable] = None,
                max_age_hours: Optional[float] = None) -> dict:
    """清 .work 里上一轮留下的中间件（频道搜索 JSON、临时日志、HLS 缓存目录）。

    反着做：只保留开发脚本/截图/配置备份，其余超过 `max_age_hours` 小时的一律删。
    传 0 就是「本轮产物也一并删掉」——开跑前和收尾都这么做，跑完不留历史文件。
    只在这个目录里动手，成片库和回收站都不碰。
    """
    keep_hours = (float(cfg["settings"].get("gc_keep_hours") or 2)
                  if max_age_hours is None else float(max_age_hours))
    deadline = time.time() - keep_hours * 3600
    removed = freed = 0
    try:
        entries = list(TMP_DIR.glob("*"))
    except OSError:
        return {"removed": 0, "freed": 0}
    for entry in entries:
        name = entry.name
        # segs 必须单独看：目录本身可能刚被写过（新的一集在下载），
        # 但里面别的集可能早就过期，要按每个子目录各自的时间判断。
        if entry.is_dir() and name == SEG_CACHE_DIR:
            removed_seg, freed_seg = _gc_seg_cache(entry, deadline)
            removed += removed_seg
            freed += freed_seg
            continue
        try:
            stamp = entry.stat().st_mtime
        except OSError:
            continue
        if stamp > deadline:
            continue
        if entry.is_dir():
            if name.startswith(_GC_DIR_PREFIX):
                size = _dir_size(entry)
                if shutil.rmtree(entry, ignore_errors=True) is None and not entry.exists():
                    removed += 1
                    freed += size
            continue
        if entry.suffix.lower() in _GC_KEEP_SUFFIX or name.startswith(_GC_KEEP_PREFIX):
            continue
        size = 0
        with contextlib.suppress(OSError):
            size = entry.stat().st_size
        if delete_file_quiet(entry):
            removed += 1
            freed += size
    if log and removed:
        log(f"  中间件已清 {removed} 个（{human_size(freed)}）：频道搜索 JSON、临时日志、缓存的旧分片")
    return {"removed": removed, "freed": freed}


def delete_file_quiet(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except OSError:
        return False


def is_elevated() -> bool:
    """当前进程是不是管理员权限。回收站只有管理员能动，别在普通权限上白删一遍。"""
    if os.name != "nt":
        return True
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def run_elevated_purge() -> tuple[bool, str]:
    """以管理员身份跑一次回收站清理（会弹一次 UAC）。

    普通权限删不动 `$Recycle.Bin`（PermissionError，已实测）。以前每轮追更都把旧成片
    丢进回收站，所以那里攒了一堆；现在改成直接删，历史遗留只要提权清这一次。
    """
    if os.name != "nt":
        return False, "这一项只在 Windows 上有"
    cmd = engine_cmd("--purge-bin", "--quiet")
    if not FROZEN and not Path(cmd[1]).exists():
        return False, f"找不到入口脚本：{cmd[1]}"
    exe = cmd[0]
    if not FROZEN and exe.lower().endswith("python.exe"):
        # 用 pythonw 提权：不弹黑框，日志照样写进 logs
        exe = exe[: -len("python.exe")] + "pythonw.exe"
    args = " ".join(f'"{a}"' if " " in a else a for a in cmd[1:])
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, args, str(TOOL_DIR), 0)
    except Exception as exc:  # noqa: BLE001
        return False, f"提权调用失败：{exc}"
    if rc <= 32:
        return False, "没有拿到管理员权限（UAC 里点了「否」）"
    return True, "已用管理员身份开始清理"


PURGE_TASK_NAME = brand.PURGE_TASK_NAME


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


_TASK_EXISTS_MEM: dict[str, tuple[float, bool]] = {}


def purge_task_exists() -> bool:
    """清理任务注册过没有（注册后由当前用户以最高权限跑，普通权限也能触发）。

    查单个任务名会被 SYSTEM 任务的 DACL 拒（「拒绝访问」），所以列全表找名字。
    """
    if os.name != "nt":
        return False
    now = time.time()
    hit = _TASK_EXISTS_MEM.get("v")
    if hit and now - hit[0] < 60:
        return hit[1]
    found = False
    try:
        proc = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"],
                              capture_output=True, text=True, encoding="mbcs",
                              errors="replace", creationflags=_no_window())
        found = PURGE_TASK_NAME in (proc.stdout or "")
    except Exception:  # noqa: BLE001
        found = False
    _TASK_EXISTS_MEM["v"] = (now, found)
    return found


_PURGE_TRIGGER_MEM: dict[str, float] = {}


def run_purge_task(log: Optional[Callable] = None, min_gap: float = 300.0) -> bool:
    """触发一次已注册的清理任务（普通权限就能 Run，任务本身按最高权限跑）。

    回收站受系统保护，普通权限删不动，也不该让用户再去点 UAC；
    注册一次之后，所有清理都交给后台任务跑。`min_gap` 秒内重复调用直接认为已清过，
    免得一轮里启动+收尾各踢一次、日志里反复写同一句。
    """
    if not purge_task_exists():
        if log:
            log("  回收站：后台清理任务还没装，装一次之后就不用再管（装的时候弹一次 UAC）")
        return False
    last = _PURGE_TRIGGER_MEM.get("t") or 0.0
    if time.time() - last < min_gap:
        return True
    try:
        proc = subprocess.run(["schtasks", "/Run", "/TN", PURGE_TASK_NAME],
                              capture_output=True, text=True, encoding="mbcs",
                              errors="replace", creationflags=_no_window())
    except Exception as exc:  # noqa: BLE001
        if log:
            log(f"  回收站：触发后台清理失败（{exc}）")
        return False
    ok = proc.returncode == 0
    if ok:
        _PURGE_TRIGGER_MEM["t"] = time.time()
    if log:
        if ok:
            log("  回收站：已交给后台清理任务（最高权限跑，不用点 UAC）")
        else:
            detail = (proc.stderr or proc.stdout or "").strip()[-160:]
            log(f"  回收站：后台清理任务没启动（{detail or '无输出'}）")
    return ok


def register_purge_task() -> tuple[bool, str]:
    """注册「每小时自动清一次回收站」的计划任务。

    以**当前用户 + 最高权限**注册：创建时需要管理员（安装时弹一次 UAC），
    之后每次运行都由计划任务直接以提权身份跑，不再弹窗；因为任务属于当前用户，
    普通权限下 GUI 也能 `/Run` 踢它。
    """
    if os.name != "nt":
        return False, "这一项只在 Windows 上有"
    cmd = engine_cmd("--purge-bin", "--quiet")
    if not FROZEN and not Path(cmd[1]).exists():
        return False, f"找不到入口脚本：{cmd[1]}"
    exe = Path(cmd[0])
    if not FROZEN and exe.name.lower() == "python.exe":
        pyw = exe.with_name("pythonw.exe")
        if pyw.exists():
            exe = pyw                      # 用 pythonw：跑起来不闪黑框
    cmd = f'"{exe}" ' + " ".join(f'"{a}"' if " " in a else a for a in cmd[1:])
    user = f'{os.environ.get("USERDOMAIN") or "."}\\{os.environ.get("USERNAME") or ""}'
    try:
        proc = subprocess.run(
            ["schtasks", "/Create", "/TN", PURGE_TASK_NAME, "/TR", cmd,
             "/SC", "HOURLY", "/MO", "1", "/RU", user, "/RL", "HIGHEST", "/F"],
            capture_output=True, text=True, encoding="mbcs", errors="replace",
            creationflags=_no_window())
    except Exception as exc:  # noqa: BLE001
        return False, f"创建计划任务失败：{exc}"
    _TASK_EXISTS_MEM.clear()
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-300:]
        return False, detail or "schtasks 返回失败"
    return True, f"已注册每小时自动清理：{PURGE_TASK_NAME}（{user} · 最高权限）"


def gc_logs(cfg: dict, log: Optional[Callable] = None) -> int:
    """日志只留最近 `log_keep_days` 天，免得 logs 目录一年攒出上千个文件。

    回收站清理清单（每清一次一个目录）数量上限更严：只留最近 100 份，
    否则半天就能攒出上百个文件。
    """
    keep_days = int(cfg["settings"].get("log_keep_days") or 30)
    deadline = time.time() - keep_days * 86400
    removed = 0
    try:
        entries = [p for p in LOG_DIR.glob("*.log") if p.is_file()]
    except OSError:
        return 0
    purges = sorted((p for p in entries if p.name.startswith("recycle_purge_")),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    stale_purges = set(purges[100:])
    for entry in entries:
        try:
            too_old = entry.stat().st_mtime < deadline or entry in stale_purges
            if too_old and delete_file_quiet(entry):
                removed += 1
        except OSError:
            continue
    if log and removed:
        log(f"  旧日志已清 {removed} 个（只留最近 {keep_days} 天 / 100 份回收站清单）")
    return removed


# --------------------------------------------------------------------------
# 回收站：视频留着，别的一律彻底删除（不用再手动清空）
# --------------------------------------------------------------------------
VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".mov", ".flv", ".f4v", ".ts", ".m2ts", ".mts",
    ".wmv", ".m4v", ".webm", ".rmvb", ".rm", ".mpg", ".mpeg", ".3gp", ".vob",
    ".ogv", ".divx", ".asf",
}

# 小于 1MB 的「视频」不当视频看：那是下载失败的空壳/碎片，留在回收站没意义
KEEP_VIDEO_MIN_BYTES = 1 << 20


def _recycle_bin_roots() -> list[Path]:
    roots: list[Path] = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        base = Path(f"{letter}:\\$Recycle.Bin")
        with contextlib.suppress(OSError):
            if base.is_dir():
                roots.append(base)
    return roots


def _own_output_dirs(cfg: dict) -> list[str]:
    """清单里所有成片/素材所在目录（小写、去尾分隔符）。

    回收站里的视频只有原路径落在这些目录下，才算「本工具自己丢进去的旧成片」，
    别人删掉的视频一律不碰。
    """
    dirs: set[str] = set()
    for item in cfg.get("items") or []:
        for key in ("merged_file", "output_dir", "material_dir"):
            raw = str(item.get(key) or "").strip()
            if not raw:
                continue
            path = Path(raw)
            folder = path if not path.suffix else path.parent
            dirs.add(str(folder).rstrip("\\/").lower())
    return sorted(d for d in dirs if d)


def _recycle_origin(ent: Path) -> str:
    return _recycle_original_path(ent.with_name("$I" + ent.name[2:]))


def _origin_under(origin: str, dirs: list[str]) -> bool:
    low = (origin or "").rstrip("\\/").lower().replace("/", "\\")
    if not low:
        return False
    return any(low.startswith(d.replace("/", "\\") + "\\") for d in dirs)


def scan_recycle_bin(keep_exts: Optional[set] = None,
                     own_dirs: Optional[list[str]] = None) -> dict:
    """清点回收站：非视频进 kill，视频进 keep。$R 是数据，$I 是原路径元数据。

    被删的整个文件夹只要里面还有视频，就整体保留（不拆开删，免得动到视频）。
    例外：`own_dirs` 里的旧成片（本工具追更时换下来的）已经并进新成片了，
    留着只是白占地方，归到 kill 一起清掉。
    """
    keep = {str(e).lower() for e in (keep_exts or VIDEO_EXTS)}
    own = [d.rstrip("\\/").lower() for d in (own_dirs or []) if d]
    kill: list[tuple[Path, str, int]] = []
    kept: list[Path] = []
    kept_dirs: list[Path] = []
    errors: list[str] = []
    freed = 0
    for root in _recycle_bin_roots():
        try:
            buckets = [p for p in root.iterdir() if p.is_dir()]
        except OSError as exc:
            errors.append(f"{root}（{exc.__class__.__name__}）")
            continue
        for bucket in buckets:
            try:
                entries = list(bucket.iterdir())
            except OSError as exc:
                errors.append(f"{bucket}（{exc.__class__.__name__}）")
                continue
            for ent in entries:
                if not ent.name.startswith("$R"):
                    continue
                if ent.is_dir():
                    size = 0
                    has_video = False
                    with contextlib.suppress(OSError):
                        for sub in ent.rglob("*"):
                            if sub.is_file():
                                with contextlib.suppress(OSError):
                                    got = sub.stat().st_size
                                    size += got
                                    if (sub.suffix.lower() in keep
                                            and got >= KEEP_VIDEO_MIN_BYTES):
                                        has_video = True
                    if has_video:
                        kept_dirs.append(ent)
                        continue
                    kill.append((ent, "", size))
                    freed += size
                    continue
                ext = ent.suffix.lower()
                size = 0
                with contextlib.suppress(OSError):
                    size = ent.stat().st_size
                if ext in keep and size >= KEEP_VIDEO_MIN_BYTES:
                    if own and _origin_under(_recycle_origin(ent), own):
                        kill.append((ent, ext, size))
                        freed += size
                        continue
                    kept.append(ent)
                    continue
                kill.append((ent, ext, size))
                freed += size
    return {"kill": kill, "keep": kept, "keep_dirs": kept_dirs,
            "errors": errors, "freed": freed}


def _recycle_original_path(meta: Path) -> str:
    """从 $I 元数据里读出被删文件的原路径（Windows Vista 以后的格式）。"""
    try:
        raw = meta.read_bytes()
    except OSError:
        return ""
    if len(raw) < 28:
        return ""
    try:
        length = int.from_bytes(raw[24:28], "little")
        if length <= 0:
            return ""
        text = raw[28:28 + length].decode("utf-16-le", errors="ignore")
        return text.rstrip("\x00")
    except Exception:  # noqa: BLE001
        return ""


def purge_recycle_bin(log: Optional[Callable] = None, dry_run: bool = False,
                      keep_exts: Optional[set] = None,
                      own_dirs: Optional[list[str]] = None) -> dict:
    """彻底删除回收站里非视频的项，别的视频留着。dry_run 只统计不动手。

    `own_dirs` 给定时，本工具追更换下来的旧成片（原路径在这些目录下、内容已经并进
    新成片）也一起删，不再让它们堆在回收站里等人手动清。
    删之前先把「原路径 + 大小」写到 logs/recycle_purge_*.log，事后可查。
    """
    info = scan_recycle_bin(keep_exts, own_dirs=own_dirs)
    removed = 0
    freed = 0
    failed: list[str] = []
    report = None
    if info["kill"] and not dry_run:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        with contextlib.suppress(OSError):
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            report = LOG_DIR / f"recycle_purge_{stamp}.log"
            with open(report, "w", encoding="utf-8") as fh:
                fh.write(f"# 回收站清理清单 {now_text()}（别的视频保留，本工具旧成片与其余垃圾彻底删除）\n")
                for ent, ext, size in sorted(info["kill"], key=lambda x: -x[2]):
                    origin = _recycle_original_path(ent.with_name("$I" + ent.name[2:]))
                    fh.write(f"{human_size(size)}\t{ext or '(目录)'}\t{origin or ent.name}\n")
    aborted = False
    for ent, _ext, size in info["kill"]:
        if dry_run:
            removed += 1
            freed += size
            continue
        meta = ent.with_name("$I" + ent.name[2:])
        try:
            if ent.is_dir():
                shutil.rmtree(ent)
            else:
                ent.unlink()
            with contextlib.suppress(OSError):
                meta.unlink()
            removed += 1
            freed += size
        except OSError as exc:
            failed.append(f"{ent.name}（{exc.__class__.__name__}）")
            # 一个都没删成、连续被拒：是权限不够，别在几千个文件上白跑一遍
            if removed == 0 and len(failed) >= 3:
                aborted = True
                break
    result = {"deleted": removed, "kept": len(info["keep"]),
              "kept_dirs": len(info["keep_dirs"]), "freed": freed,
              "failed": failed, "errors": info["errors"], "dry_run": dry_run,
              "aborted": aborted, "report": str(report or "")}
    if log and (removed or info["keep"] or failed):
        verb = "可删" if dry_run else "已彻底删除"
        kept_bit = f"保留 {len(info['keep'])} 个视频"
        if info["keep_dirs"]:
            kept_bit += f"、{len(info['keep_dirs'])} 个含视频的文件夹"
        log(f"  回收站：{verb} {removed} 项（{human_size(freed)}），{kept_bit}")
        if report:
            log(f"  回收站：清理清单已留档 {report.name}")
        if aborted:
            log(f"  回收站：普通权限动不了，本次自动跳过 {len(info['kill'])} 项"
                f"（追更已改为直接删旧片，回收站不会再堆本工具的东西）")
        elif failed:
            log(f"  回收站：{len(failed)} 项被系统拒绝（{failed[0]}），本次自动跳过")
    return result


def run_item(item: dict, cfg: dict, state: dict, log: Callable,
             progress: Optional[Callable] = None, dry_run: bool = False) -> dict:
    """检查并追更一个条目。返回本次结果摘要。"""
    name = item.get("name") or "未命名"
    record = state["items"].setdefault(item["id"], {})
    result = {"id": item["id"], "name": name, "status": "ok", "message": "", "new": 0,
              "have": int(item.get("have_upto") or 0), "latest": 0}

    def _mark(status, event_type: str, message: str, **fields) -> None:
        """P4 打点：没有录制器时什么都不做。"""
        if _rec is not None and _tid and _st is not None:
            _rec.step(_tid, status, event_type, message, **fields)

    def _finish(res: dict) -> dict:
        """界面要一眼看到「本地到第几集、源上最新第几集」，出口处统一补齐。"""
        res["have"] = int(item.get("have_upto") or 0)
        if not res.get("latest"):
            try:
                res["latest"] = int(getattr(check, "latest", 0) or 0)
            except NameError:
                res["latest"] = 0
        # Telegram 频道的 latest 是「频道最新第几集」，和网页源一致地显示出来
        if int(res["latest"] or 0) > 0:
            item["source_latest"] = int(res["latest"])
        # P4：条目的收尾统一在这里写任务终态，避免每个 return 分支各写一遍
        rec, tid = _rec_task(item)
        st = _task_status()
        if rec is not None and tid:
            res["task_id"] = tid
            state_txt = str(res.get("status") or "ok")
            if state_txt == "error":
                rec.fail(tid, "ITEM_ERROR", str(res.get("message") or "处理失败"))
            elif state_txt == "skip":
                if st is not None:
                    rec.step(tid, st.NEEDS_ATTENTION, "skipped", str(res.get("message") or ""))
            else:
                rec.finish(tid, str(res.get("message") or "完成"))
        return res
    item["last_check"] = now_text()
    if progress:
        progress(0.0, "检查更新…")
    _rec, _tid = _rec_task(item)
    _st = _task_status()
    if _rec is not None and _tid and _st is not None:
        _rec.step(_tid, _st.PREPARING, "checking", "检查更新…")
    else:
        _rec, _tid, _st = None, None, None

    if item.get("kind") == "localhttp":
        # 本机 HTTP 片源（端到端回归）：只读目录 + 取素材，合并/入库走原路
        from engine import localhttp as _localhttp
        check = _localhttp.check(item, cfg, log)
    else:
        # v1.15.15：条目自己那一侧先查；它读不出来时，切到另一侧再试一次
        # （影库页面挂了不代表频道也没动静，别一侧失败就整条失败）
        side = side_of(item)
        check = check_side(item, side, cfg, log, progress)
        if check.error:
            other = other_side(side)
            if side_ready(item, other):
                alt_check = check_side(item, other, cfg, log, progress)
                if not alt_check.error and int(getattr(alt_check, "latest", 0) or 0) > 0:
                    log(f"  ✗ {SIDE_LABELS[side]}：{check.error}")
                    log(f"  ✓ 改用{SIDE_LABELS[other]}：{alt_check.note}")
                    item["side_fallback"] = now_text()
                    check = alt_check
                else:
                    activate_side(item, side)     # 另一侧同样不行，切回去按原侧报错
    if check.error:
        item["last_result"] = f"检查失败：{check.error}"
        record.update({"last_check": item["last_check"], "last_result": item["last_result"]})
        result.update(status="error", message=check.error)
        log(f"  ✗ {check.error}")
        return _finish(result)

    log(f"  {check.note}")
    have = reconcile_have_upto(item, log)

    # v1.15.15 双侧比数：同一条目影库/Telegram 两边各出一份集数，谁更能补这轮就用谁。
    # 放在「采纳更全的源」之前，这样切到影库侧时后面那段采纳动作用的是赢的那一侧。
    if _race_enabled(cfg) and item.get("kind") != "localhttp":
        raced = race_sides(item, cfg, log, have, check, side_of(item))
        if raced:
            check = raced["check"]

    # 多源：这次选中的可能就是另一个源，采纳它，下次也默认用它（集数一样时不会再摇摆）
    chosen_id = (check.source_id or "").strip()
    chosen_url = normalize_series_url(check.source_url or "")
    if chosen_url and chosen_id:
        old_id = (item.get("source_id") or "youzi").strip()
        old_url = normalize_series_url(item.get("url") or "")
        if (chosen_id, chosen_url) != (old_id, old_url):
            label = SRC_LABELS.get(chosen_id, chosen_id)
            item["source_id"] = chosen_id
            item["url"] = chosen_url
            item["source_title"] = check.source_title or item.get("source_title") or ""
            log(f"  改用 {label}（第 {check.latest} 集最全）")
    if _sources_stale(item):
        # 兜底：候选源该刷新了（正常会在本轮预读前统一补齐，走到这里的多是单条重跑）
        with contextlib.suppress(Exception):
            refresh_sources(item, cfg, log)

    if item.get("kind") == "telegram":
        fresh = check.new_messages or []
        last_seen = int(item.get("last_message_id") or 0)
        newest = int(getattr(check, "latest_msg", 0) or 0) or last_seen
        if not last_seen and not have:
            # v1.15.14：以前这里只记一条基线就返回，用户第一次点「开始追更」一个文件都不下，
            # 非得再点一次才动。首次添加就按剧集本身补（和网页源 have=0 时同一个口径），
            # 只补认得出集数的那条连续链，认不出集数的视频照旧不碰（下面的集数判定会拦）。
            item["last_message_id"] = newest
            log("  首次追更：从频道里认得出的集数开始补（认不出的视频不动）")
        if not int(getattr(check, "latest", 0) or 0):
            # 集数都认不出来：如实报，别把整频道的视频当成这部剧的新集
            item["last_result"] = check.note
            record.update({"last_check": item["last_check"], "last_result": check.note})
            result.update(status="skip", message=check.note)
            log(f"  {check.note}")
            return _finish(result)
        if not fresh:
            item["last_message_id"] = max(last_seen, newest)
            latest_ch = int(getattr(check, "latest", 0) or 0)
            if latest_ch and latest_ch < have:
                # 频道里能认出来的集数比本地少：本地领先，不是"已最新"
                note = f"本地领先 {have - latest_ch} 集（频道只到第 {latest_ch} 集）"
                item["last_result"] = note
                record.update({"last_check": item["last_check"], "last_result": note})
                result.update(status="skip", message=note)
                log(f"  {note}")
                return _finish(result)
            item["last_result"] = "已是最新"
            record.update({"last_check": item["last_check"], "last_result": "已是最新"})
            result.update(message="已是最新")
            log("  没有新视频")
            return _finish(result)

        # 只补「本地之后连续的那一段」：中间缺集就停在缺口前，别让成片集数整体错位
        by_ep = {int(m["ep"]): m for m in fresh if int(m.get("ep") or 0)}
        if by_ep:
            chain: list[dict] = []
            ep = have + 1
            while ep in by_ep:
                chain.append(by_ep[ep])
                ep += 1
            if not chain:
                item["last_result"] = f"频道里没有第 {have + 1} 集，先不追"
                record.update({"last_check": item["last_check"],
                               "last_result": item["last_result"]})
                result.update(status="skip", message=item["last_result"])
                log(f"  频道里没有第 {have + 1} 集，先停在这里等下一条")
                return _finish(result)
            if len(chain) < len(fresh):
                rest = sorted(e for e in by_ep if e > int(chain[-1]["ep"]))
                log(f"  第 {ep} 集频道里没有，本次先补到第 {chain[-1]['ep']} 集"
                    f"（另有 {len(rest)} 集排在缺口后面）")
                fresh = chain

        cap = int(cfg["settings"].get("telegram_max_per_run") or 0)
        if cap and len(fresh) > cap:
            log(f"  本次先补 {cap} 集（settings.telegram_max_per_run，剩下的下次接着补）")
            fresh = fresh[:cap]

        if dry_run:
            got = [int(m.get("ep") or 0) for m in fresh if int(m.get("ep") or 0)]
            span = f"（第 {got[0]}–{got[-1]} 集）" if got else ""
            result.update(status="pending", new=len(fresh),
                          message=f"发现 {len(fresh)} 个新视频{span}（试运行不下载）")
            log(f"  试运行：发现 {len(fresh)} 个新视频{span}，未下载")
            item["last_result"] = result["message"]
            return _finish(result)
        # 搜索只给到「带正文的封面消息」，视频本身常常没正文：真要下载了，再按消息区间去捞
        if any(m.get("need_locate") for m in fresh):
            located: list[dict] = []
            for m in fresh:
                if not m.get("need_locate"):
                    located.append(m)
                    continue
                hit = _tg_locate(item, cfg, m, log)
                if not hit:
                    # 缺口就停在这里，别让成片集数错位
                    rest = sum(1 for x in fresh if int(x.get("ep") or 0) > int(m.get("ep") or 0))
                    if rest:
                        log(f"  第 {m.get('ep')} 集没定位到视频，后面 {rest} 集等下次")
                    break
                hit["ep"] = int(m.get("ep") or 0)
                located.append(hit)
            fresh = located
            if not fresh:
                item["last_result"] = f"频道里有第 {have + 1} 集的正文，但旁边没定位到视频"
                record.update({"last_check": item["last_check"],
                               "last_result": item["last_result"]})
                result.update(status="skip", message=item["last_result"])
                return _finish(result)

        # 状态名用字符串写（与 domain/task.py 的常量同值）：这里 _st 可能是 None，
        # 走 _mark 时本来就会被跳过，不适合写成 _st.DOWNLOADING 这种属性访问。
        _mark("DOWNLOADING", "downloading", f"开始下载 {len(fresh)} 个新视频")
        downloaded = download_telegram(item, fresh, cfg, log, _scaled_progress(progress, 0.0, 0.7))
        if not downloaded:
            raise RuntimeError("新视频下载后没有找到文件")
        if not item.get("auto_merge", True):
            item["last_message_id"] = max(int(m["id"]) for m in fresh)
            item["last_result"] = f"已下载 {len(downloaded)} 个新视频（未合并）"
            record.update({"last_check": item["last_check"], "last_result": item["last_result"]})
            result.update(new=len(downloaded), message=item["last_result"])
            return _finish(result)

        # 素材命名守「剧名-集数.mp4」：认得出集数的按集数落盘，认不出的接在后面补号
        renamed: list[Path] = []
        base = safe_name(item["name"])
        material_dir = Path(item.get("material_dir") or cfg["settings"]["material_dir"])
        ep_by_id = {int(m["id"]): int(m.get("ep") or 0) for m in fresh}
        # 不限频道时集数分散在多个频道，各频道的消息 ID 会撞号：文件名里的 ID 反查
        # 已经不可靠，下载函数直接把「文件→集数」交过来，优先用它。
        ep_by_file = {str(p): int(ep) for p, ep in (item.pop("_tg_last_files", None) or [])}
        used: set[int] = set()
        next_ep = have + 1
        for path in downloaded:
            mid = 0
            mm = re.match(rf"^{re.escape(base)}-(\d+)_", path.name)
            if mm:
                mid = int(mm.group(1))
            ep = ep_by_file.get(str(path)) or ep_by_id.get(mid) or 0
            if ep <= have or ep in used:
                while next_ep in used:
                    next_ep += 1
                ep = next_ep
            used.add(ep)
            target = material_dir / f"{base}-{ep}.mp4"
            if path != target:
                managed = _managed_mod()
                if target.exists():
                    # P5 / T5.3：同名素材不一定是自己的——可能用户在同一目录放过文件。
                    # 受管的（以前下过）直接替换；不在清单里的让名字，绝不删。
                    owned = bool(managed is None or managed.is_managed(target))
                    if owned:
                        with contextlib.suppress(OSError):
                            target.unlink()
                    else:
                        paths_mod = _paths_mod()
                        alt = (paths_mod.unique_path(target) if paths_mod is not None
                               else target.with_name(f"{target.stem}_1{target.suffix}"))
                        log(f"  素材 {target.name} 已存在且不是本程序下的，改用 {alt.name}")
                        target = alt
                _move_into_place(path, target)
                if managed is not None:
                    managed.mark(target, kind=managed.MATERIAL, item_id=str(item.get("id") or ""),
                                 origin="download")
            renamed.append(target)

        def _ep_of_path(p: Path) -> int:
            m = re.search(r"-(\d+)\.mp4$", p.name)
            return int(m.group(1)) if m else 0

        renamed.sort(key=_ep_of_path)
        downloaded = renamed
    else:
        latest = int(check.latest or 0)
        if not latest:
            # 站点这次没给出集数：不能跟着说"已是最新"（那是猜的），照实写检查备注
            note = check.note or "站点没给出最新集数"
            item["last_result"] = note
            record.update({"last_check": item["last_check"],
                           "last_result": note})
            result.update(status="skip", message=note)
            log(f"  {note}")
            return _finish(result)
        if latest < have:
            # 逐集对齐：本地比源还多集（换源/源回退后常见），绝不能说"已是最新"。
            # 这种情况不下载、不合并，但要如实报出来，让清单上那一行能看出异常。
            note = f"本地领先 {have - latest} 集（源只到第 {latest} 集）"
            item["last_result"] = note
            record.update({"last_check": item["last_check"], "last_upto": have,
                           "last_result": note})
            result.update(status="skip", message=note)
            log(f"  {note}：本地第 {have} 集，站点第 {latest} 集，没有可补的新集")
            return _finish(result)
        if latest <= have:
            item["last_result"] = "已是最新"
            record.update({"last_check": item["last_check"], "last_upto": have,
                           "last_result": item["last_result"]})
            result.update(message=item["last_result"])
            log(f"  已是最新：本地第 {have} 集，站点第 {latest} 集")
            return _finish(result)
        targets = [ep for ep in check.episodes
                   if ep.index > have and not ep.locked]
        if not targets:
            item["last_result"] = "新集需要解锁，暂时跳过"
            record.update({"last_check": item["last_check"], "last_result": item["last_result"]})
            result.update(status="skip", message=item["last_result"])
            log("  新集处于锁定状态，跳过")
            return _finish(result)
        log(f"  发现 {len(targets)} 个新集：第 {targets[0].index}–{targets[-1].index} 集")
        if dry_run:
            result.update(status="pending", new=len(targets),
                          message=f"发现 {len(targets)} 个新集（试运行不下载）")
            item["last_result"] = result["message"]
            record.update({"last_check": item["last_check"], "last_result": item["last_result"]})
            return _finish(result)
        _mark("DOWNLOADING", "downloading", f"开始下载 {len(targets)} 集")
        downloaded = download_catalog(item, targets, cfg, log, _scaled_progress(progress, 0.0, 0.7))

    if len(downloaded) < 1:
        raise RuntimeError("没有可合并的新素材")

    old_file = Path(item["merged_file"]) if item.get("merged_file") else None
    if old_file and not old_file.exists():
        # 老成片被移动/改名时，按同目录同剧名找集数最大的那个
        folder = old_file.parent
        candidates = [p for p in folder.glob(f"{safe_name(item['name'])}*.mp4") if p.is_file()]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        old_file = candidates[0] if candidates else None
        if old_file:
            log(f"  原成片不在了，改用同目录的 {old_file.name} 作为底片")
            item["merged_file"] = str(old_file)

    log(f"  合并：{'旧成片 + ' if old_file else ''}{len(downloaded)} 个新集")
    # P5：老成片先登记成受管，否则冲突判定会把它当成"别人的文件"而改名
    _claim_item_output(item)
    actions = _rule_actions_for(item)
    naming_template = str(actions.get("naming") or "")
    rule_dir = str(actions.get("target_dir") or "").strip()
    if rule_dir and not item.get("output_dir"):
        item["output_dir"] = rule_dir
        log(f"  规则指定目标目录：{rule_dir}")
    _mark("VERIFYING", "merge_start", f"合并 {len(downloaded)} 个新集",
          target_path=item.get("merged_file"))
    final_path, start, end = merge_incremental(old_file, downloaded, item, cfg, log,
                                               _scaled_progress(progress, 0.7, 1.0),
                                               naming_template=naming_template)
    _mark("ORGANIZING", "merge_done", f"新成片 {final_path.name}", target_path=str(final_path))

    if old_file and old_file.exists() and old_file.resolve() != final_path.resolve():
        ok, why = _old_movie_really_superseded(old_file, final_path)
        if ok:
            _drop_old_files([old_file], cfg, log, "成片")
        else:
            log(f"  旧成片先留着（{why}），确认没问题再删：{old_file}")
    cleanup_downloaded(downloaded, item, cfg, log)

    item["merged_file"] = str(final_path)
    item["output_dir"] = str(final_path.parent)
    item["have_upto"] = int(end or item.get("have_upto") or 0)
    item["last_result"] = f"已更新到第 {item['have_upto']} 集"
    record.update({
        "last_check": item["last_check"],
        "last_upto": item["have_upto"],
        "merged_file": item["merged_file"],
        "last_result": item["last_result"],
        "last_size": final_path.stat().st_size if final_path.exists() else 0,
    })
    result.update(new=len(downloaded), message=item["last_result"], output=str(final_path))
    log(f"  ✓ 完成：{final_path}（{human_size(final_path.stat().st_size)}）")
    return _finish(result)


# --------------------------------------------------------------------------
# 全部执行
# --------------------------------------------------------------------------
def run_all(cfg: dict, state: dict, log: Callable,
            progress: Optional[Callable] = None, dry_run: bool = False,
            only_id: str = "", board: Optional["ProgressBoard"] = None,
            recorder=None) -> list[dict]:
    items = [i for i in cfg["items"] if i.get("enabled") or only_id]
    if only_id:
        items = [i for i in cfg["items"] if i["id"] == only_id]
    results: list[dict] = []
    total = max(1, len(items))
    board = board or ProgressBoard(mode="check" if dry_run else "full",
                                   dry_run=dry_run, total=len(items))
    board.start()
    summary = ""
    # P4：本轮当成一个 run 任务，每部是它的子任务。录制器拿不到就整轮不打点。
    _tm = _task_mod()
    _tk = _task_status()
    rec = recorder or (_tm.active() if _tm else None)
    run_task = None
    if rec is not None and _tk is not None:
        with contextlib.suppress(Exception):
            run_task = rec.create_run(
                "一轮只检查" if dry_run else "一轮追更",
                mode="check" if dry_run else "full", total=len(items))
            # run 任务创建后立刻进 PREPARING：PENDING→COMPLETED 是状态机不允许的跳步
            rec.step(run_task, _tk.PREPARING, "run_started",
                     f"{'只检查' if dry_run else '追更'}开始：{len(items)} 条")
            rec.activity("info", "run_start",
                         f"{'只检查' if dry_run else '追更'}开始：{len(items)} 条",
                         object_type="run", object_id=run_task)
    cancelled = False
    try:
        clear_detail_cache()
        race_probe_reset(cfg)
        _TG_CHECK_MEM.clear()
        _TG_SEARCH_MEM.clear()
        # 上一轮要是异常退出，中间件可能还堆着，开跑前先扫一遍（本轮产物也不留）
        with contextlib.suppress(Exception):
            gc_work_dir(cfg, log, max_age_hours=0)
        # 先跟磁盘对账：成片被改名合并过的话，清单要跟上真实文件，别守着旧路径
        merged = dedupe_items(cfg, log)
        moved = reconcile_items(cfg, log=log)
        # 再把「本地到第几集」跟成片名对齐：历史上有素材名里的「第3期」被当成集数，
        # 记成 3 集而盘上只有 2 集，检查时就冒出「本地领先 1 集」的假警报
        healed = 0
        for _it in items:
            _before = int(_it.get("have_upto") or 0)
            if reconcile_have_upto(_it) != _before:
                healed += 1
        if merged or moved or healed:
            save_config(cfg, keep_disk_settings=True)
            if merged:
                log(f"  合并重复条目 {len(merged)} 条")
            if moved:
                log(f"  成片位置按磁盘更新 {len(moved)} 条")
            if healed:
                log(f"  集数按成片名修正 {healed} 条")
            items = ([i for i in cfg["items"] if i["id"] == only_id] if only_id
                     else [i for i in cfg["items"] if i.get("enabled")])
        workers = int(cfg["settings"].get("detail_workers") or 6)
        lib_items = [i for i in items if i.get("kind") != "telegram" and i.get("url")]
        fresh = [i for i in lib_items if cached_check_result(i, cfg) is None]
        if len(fresh) < len(lib_items):
            log("")
            log(f"沿用刚查过的结果：{len(lib_items) - len(fresh)} 条不必重新查"
                f"（{reuse_minutes(cfg)} 分钟内有效）")
        lib_items = fresh

        # 候选源过期（没建过 / 超过一周）就先补齐，后面的预读会把新地址一起读掉
        stale = [i for i in lib_items if _sources_stale(i)]
        if stale:
            log("")
            log(f"补齐候选源：{len(stale)} 条（找出同一部剧在其他源上的地址）…")
            def _refill(it: dict) -> None:
                with contextlib.suppress(Exception):
                    refresh_sources(it, cfg)

            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                list(pool.map(_refill, stale))
            save_config(cfg, keep_disk_settings=True)
            log("  候选源已更新，之后每天自动比较各源进度")

        if len(lib_items) >= 4 and workers > 1:
            log("")
            log(f"并发预读剧集页：{len(series_targets(lib_items))} 个地址，{workers} 路…")
            prefetch_details(
                lib_items, log, workers=workers, board=board,
                on_tick=(lambda frac, done, tot: progress(0.0, f"预读剧集页 {done}/{tot}")
                         if progress else None),
            )
        # Telegram：会话库是独占的（两个进程同时开就都超时），但 tgsearch 支持
        # 一个进程里并发搜多条（-batch -jobs），所以先一次性批量搜完，逐条处理时取缓存。
        tg_items = [i for i in items if i.get("kind") == "telegram"]
        if tg_items:
            pairs: list[tuple[str, str]] = []
            for it in tg_items:
                qs = _tg_queries(it.get("name") or "")
                if not qs:
                    continue
                q = qs[0]
                fixed = str(it.get("telegram_chat") or "").strip()
                if fixed:
                    pairs.append((fixed, q))
                    continue
                # 不限频道：这一部剧的集可能分散在几个频道，每个频道各排一条，
                # 检查时 _tg_probe_channels 直接取缓存，不会变成「频道数 × 8 秒」。
                multi = [str(c.get("chat") or "") for c in (it.get("telegram_chats") or [])
                         if isinstance(c, dict)]
                multi = [c for c in multi if c]
                if multi:
                    pairs.extend((c, q) for c in multi)
                else:
                    pairs.append(("", q))
            if len(pairs) > 1:
                log("")
                log(f"Telegram 频道检查：{len(pairs)} 条（一个进程内并发搜，最多 3 路）…")
                t0 = time.time()
                got = tg_prefetch_searches(pairs, cfg, log, jobs=3)
                log(f"  先搜到 {got}/{len(pairs)} 条，用时 {time.time() - t0:.1f}s")
            for it in tg_items:
                with contextlib.suppress(Exception):
                    _tg_check_cached(it, cfg, log)

        lock = threading.RLock()
        last_save = [0.0]
        # 条目 id → 这一轮给它建的任务号。重试时复用它，避免"一条失败三次"
        # 在任务表里留下三行（v1.14.0 起默认重试 2 次，这点必须先处理）。
        item_tids: dict[str, str] = {}

        def _save_maybe(force: bool = False) -> None:
            """并发跑的时候不必每条都写盘：2 秒内合并成一次，收尾再强制写。"""
            now = time.time()
            with lock:
                if not force and now - last_save[0] < 2.0:
                    return
                last_save[0] = now
                save_config(cfg, keep_disk_settings=True)
                save_state(state)

        def _one(item: dict, pos: int, show_current: bool = True,
                 reuse_task: str | None = None, attempt: int = 1) -> dict:
            with lock:
                log("")
                log(f"【{pos}/{total}】{item['name']}（{item.get('kind')}）")
            if show_current:
                board.item_start(item, pos)
            if progress and show_current:
                progress((pos - 1) / total, f"正在处理：{item['name']}")

            _tm = _task_mod()
            _tk = _task_status()
            _item_tid = None
            if rec is not None and _tm is not None and _tk is not None:
                if reuse_task:
                    # 重试走同一个任务号：FAILED → PENDING 是状态机允许的转换，
                    # run_item 随后会把它推到 PREPARING；每次尝试留一条事件
                    _item_tid = reuse_task
                    with contextlib.suppress(Exception):
                        rec.step(_item_tid, _tk.PENDING, "retry_attempt",
                                 f"第 {attempt} 次尝试（上一次失败，退避后重试）")
                else:
                    _item_tid = rec.create_item(run_task, item, status=_tk.PREPARING)
                if _item_tid:
                    item_tids[str(item.get("id"))] = _item_tid

            # 任务进度写库要节流：合并进度一秒能回调几十次，不能每次都开事务
            _last_task_progress = [0.0, -1.0]

            def item_progress(fraction: float, text: str, _pos: int = pos) -> None:
                board.set(fraction, text)
                if progress:
                    progress(((_pos - 1) + max(0.0, min(1.0, fraction))) / total, text)
                if rec is not None and _item_tid:
                    now = time.time()
                    frac = max(0.0, min(1.0, float(fraction or 0.0)))
                    if now - _last_task_progress[0] >= 0.5 or frac - _last_task_progress[1] >= 0.02:
                        _last_task_progress[0] = now
                        _last_task_progress[1] = frac
                        rec.progress(_item_tid, frac)

            try:
                return run_item(item, cfg, state, log, progress=item_progress, dry_run=dry_run)
            except Exception as exc:  # noqa: BLE001
                with lock:
                    log(f"  ✗ {exc}")
                    log(traceback.format_exc(limit=3))
                item["last_result"] = f"失败：{exc}"
                state["items"].setdefault(item["id"], {}).update(
                    {"last_check": now_text(), "last_result": item["last_result"]})
                if rec is not None and _item_tid:
                    rec.fail(_item_tid, "ITEM_CRASHED", f"{type(exc).__name__}: {exc}")
                return {"id": item["id"], "name": item["name"],
                        "status": "error", "message": str(exc), "new": 0,
                        "have": int(item.get("have_upto") or 0),
                        "latest": int(item.get("source_latest") or 0)}

        # 只检查时全是读页面+解析（剧集页已预读），并发跑不会抢带宽也不会写文件；
        # 真追更要下载和合并，仍旧一条一条来。
        check_workers = 0
        if dry_run and len(items) > 4:
            check_workers = max(2, min(8, int(cfg["settings"].get("check_workers") or 4)))
        if check_workers > 1:
            log("")
            log(f"并发检查：{len(items)} 部 / {check_workers} 路")
            order: dict[str, int] = {i["id"]: pos for pos, i in enumerate(items, 1)}
            # 同源排队：清单里绝大多数条目都在同一个站，直接开 4 路全压上去等于自己打自己，
            # 按 source_id 分闸——同源串行、跨源并行（实测 134 部仍比 1 路快数倍）。
            gate = None
            sched_mod = _sched_mod()
            if sched_mod is not None and hasattr(sched_mod, "SourceGate"):
                gate = sched_mod.SourceGate()

            def _one_gated(it, pos):
                if gate is None:
                    return _one(it, pos, False)
                with gate.hold(str(it.get("source_id") or "unknown")):
                    return _one(it, pos, False)

            with concurrent.futures.ThreadPoolExecutor(max_workers=check_workers) as pool:
                futures = [pool.submit(_one_gated, it, pos)
                           for pos, it in enumerate(items, 1)]
                for fut in concurrent.futures.as_completed(futures):
                    res = fut.result()
                    results.append(res)
                    board.item_done(res)
                    _save_maybe()
            results.sort(key=lambda r: order.get(str(r.get("id")), 0))
        else:
            # 条目失败重试：v1.14.0 起默认 2 次（会话库被占用、站点抽风这类
            # 瞬时故障当天能自愈），退避 30/60/120… 秒。写 0 仍然等于不重试。
            try:
                max_retries = max(0, int(cfg["settings"].get(
                    "item_retries", DEFAULT_ITEM_RETRIES)))
            except (TypeError, ValueError):
                max_retries = DEFAULT_ITEM_RETRIES
            sched = _sched_mod() if max_retries else None
            # item_retries 是"重试几次"，调度器算的是"总共尝试几次"：+1 对齐
            attempt_cap = max_retries + 1
            for pos, item in enumerate(items, 1):
                # 取消只在下一条目边界生效：正在跑的那条不打断，避免半个文件
                if rec is not None and run_task and rec.cancel_requested(run_task):
                    cancelled = True
                    log("")
                    log(f"  已请求取消：第 {pos} 条起不再处理（共跳过 {len(items) - pos + 1} 条）")
                    if _tk is not None:
                        rec.event(run_task, "cancelled_before_item",
                                  f"跳过 {len(items) - pos + 1} 条")
                    break
                res = _one(item, pos)
                # 失败重试（v1.14.0 起默认 2 次，走同一个任务号，只留一行）
                attempt = 1
                while (sched is not None and str(res.get("status")) == "error"
                       and attempt < attempt_cap):
                    plan = sched.retry_plan(attempt, attempt_cap)
                    if not plan.get("should_retry"):
                        break
                    log(f"  ↻ 第 {attempt} 次重试（{plan['delay_seconds']} 秒后）")
                    if _sleep_cancellable(plan["delay_seconds"], run_task, rec):
                        cancelled = True
                        log("  等待重试期间收到取消请求，不再重试")
                        break
                    attempt += 1
                    res = _one(item, pos, show_current=False,
                               reuse_task=item_tids.get(str(item.get("id"))),
                               attempt=attempt)
                results.append(res)
                board.item_done(res)
                _save_maybe(force=True)
                if cancelled:
                    break
                if pos < total and not dry_run:
                    # 剧集页已经预读过，逐个之间不必再等满 2 秒，只留一点间隔给站点
                    time.sleep(0.2)

        updated = [r for r in results if r.get("new")]
        failed = [r for r in results if r.get("status") == "error"]
        # 本地领先（本地比源多集）既不算更新也不算失败，但它必须出现在汇总里：
        # 以前这类条目被算进"已最新"，用户看到"本地 15 集 / 源最新 12 集 / 已是最新"
        ahead = [r for r in results
                 if str(r.get("message") or "").startswith("本地领先")]
        summary = f"检查 {len(results)} 部，更新 {len(updated)} 部"
        if ahead:
            summary += f"，本地领先 {len(ahead)} 部"
        if failed:
            summary += f"，失败 {len(failed)} 部"
        state["last_run"] = now_text()
        state["last_summary"] = summary
        save_config(cfg, keep_disk_settings=True)
        save_state(state)
        if progress:
            progress(1.0, "本轮检查结束")
        # 收尾统一清理：中间件、过期日志、回收站里本工具自己的旧成片
        log("")
        with contextlib.suppress(Exception):
            gc_work_dir(cfg, log, max_age_hours=0)
        with contextlib.suppress(Exception):
            gc_logs(cfg, log)
        if not dry_run and cfg["settings"].get("purge_recycle_bin", True):
            own = (_own_output_dirs(cfg)
                   if cfg["settings"].get("purge_own_videos", True) else None)
            with contextlib.suppress(Exception):
                if is_elevated():
                    purge_recycle_bin(log, own_dirs=own)
                else:
                    # 普通权限删不动 $Recycle.Bin：交给后台任务（最高权限跑），仍然是全自动
                    run_purge_task(log)
        log("")
        log(f"=== {summary} ===")
        for res in updated:
            log(f"  · {res['name']}：{res['message']}")
        for res in failed:
            log(f"  ! {res['name']}：{res['message']}")
    finally:
        board.finish(summary or "运行中断（异常退出）")
        # P4：run 任务的终态也在这里统一写（异常中断也要留痕）
        if rec is not None and run_task and _tk is not None:
            with contextlib.suppress(Exception):
                if summary:
                    rec.finish(run_task, summary,
                               status=_tk.CANCELLED if cancelled else _tk.COMPLETED)
                else:
                    rec.fail(run_task, "RUN_CRASHED", "本轮异常中断，详见日志")
                rec.activity("info", "run_done", summary or "本轮异常中断",
                             object_type="run", object_id=run_task)
    return results


# --------------------------------------------------------------------------
# 自动匹配片源（把成片名对到 youzi 剧集页）
# --------------------------------------------------------------------------
def normalize_title(text: str) -> str:
    text = re.sub(r"[《》【】\[\]（）()\s·:：,，.。!！?？\-_]", "", text or "")
    return text.lower()


# 「XX版」里这些是画质/剪辑修饰，不算另一版：`剧名完整版` 与 `剧名` 是同一版
_EDITION_IGNORE = ("完整", "未删减", "导演剪辑", "高清", "超清", "蓝光", "国语", "中字", "原声")


def split_title_tag(text: str) -> tuple[str, str]:
    """把同一部剧的不同写法拆成 (基名, 版本标记)。

    认四种可判定的写法：末尾括号「剧名（aa）」、末尾「51版 / 2048版 / 黄果版」、
    末尾分隔符+短代号「剧名-aa」。「上篇 / 下篇 / 番外 / 特别篇」这类是另一部作品，
    不当版本标记处理；`完整版 / 未删减版` 这类画质剪辑修饰也不当另一版（归回族里）。
    """
    text = (text or "").strip()
    text = strip_season(text).strip()
    m = re.search(r"[（(]\s*([^（）()]{1,8})\s*[）)]\s*$", text)
    if m:
        tag = m.group(1).strip()
        base = text[:m.start()].strip(" -_·：:")
        if base and not re.search(r"上|下|中|番外|特别|特辑|篇|剧场|合集", tag):
            if any(w in tag for w in _EDITION_IGNORE):
                return base, ""          # 「（完整版）」只是修饰，归回族里
            return base, tag
    m = re.search(r"([0-9一二三四五六七八九十]{1,4}版)\s*$", text)
    if m:
        base = text[:m.start()].strip(" -_·：:")
        if base:
            return base, m.group(1)
    # 文字版名（黄果版 / 无码版 / 重制版）：只认末尾 1–2 个字 + 「版」。
    # 限定 1–2 字是因为「韵母攻略黄果版」这种长名字里，往左多取一个字就会把剧名吃掉。
    m = re.search(r"([\u4e00-\u9fffA-Za-z]{1,2})版\s*$", text)
    if m:
        tag = m.group(1)
        base = text[:m.start()].strip(" -_·：:")
        if (base and len(base) >= 2
                and not re.search(r"上|下|中|番外|特别|特辑|篇|剧场|合集", tag)):
            if any(w in m.group(0) for w in _EDITION_IGNORE):
                return base, ""          # 「完整版 / 未删减版」只是修饰，归回族里
            return base, m.group(0)
    m = re.search(r"[-_·]\s*([0-9A-Za-z]{1,4})\s*$", text)
    if m:
        base = text[:m.start()].strip(" -_·：:")
        if base and len(base) >= 2:
            return base, m.group(1)
    return text, ""


def _same_series_score(a0: str, b0: str) -> float:
    """两个剧名（原文即可，内部会归一化）判断是不是同一部剧的两种写法。不是就返回 0。

    认三种情况：
    1. 站内写成「主标题：副标题 / 主标题，副标题」，本地只留了其中一段；
    2. 只多出一个「版 / 篇」字（花魁 → 花魁版）；
    3. 本地名是更长标题的结尾，而多出来的部分不含「上下番外篇版季」这类分卷词。
    「上/下/番外/2048版/黄果」这类分卷词一律不认，免得把另一部当成同一部。
    注意：分隔符必须在归一化之前切，否则冒号已经被抹掉了。
    """
    a, b = normalize_title(a0), normalize_title(b0)
    if not a or not b or a == b:
        return 0.0
    for x0, y0 in ((a0, b0), (b0, a0)):
        parts = [normalize_title(p) for p in re.split(r"[：:·|｜，,]", y0) if p.strip()]
        if len(parts) < 2:
            continue
        x = normalize_title(x0)
        xs = {x, re.sub(r"(动态漫|漫剧|短剧|合集|全集)$", "", x)}
        for idx, p in enumerate(parts):
            if len(p) >= 3 and p in xs:
                rest = "".join(q for j, q in enumerate(parts) if j != idx)
                if re.search(r"[上中下](篇|部|集|卷)|番外|特辑|剧场版|合集|"
                             r"第[0-9一二三四五六七八九十]+[季部]|篇$|版$", rest.strip()):
                    continue             # 另一半是「战国篇 / 下篇 / 第2季」这类分卷词，多半是另一部
                return 0.93              # 主标题 / 副标题之一与本地名相同
    for longer, shorter in ((a, b), (b, a)):
        if not shorter or len(shorter) < 4:
            continue
        if longer.startswith(shorter) and longer[len(shorter):].strip() in ("版", "篇"):
            return 0.93
        if longer.endswith(shorter) and longer[:-len(shorter)].strip() in ("版", "篇"):
            return 0.93
    for longer, shorter in ((a, b), (b, a)):
        if len(shorter) >= 4 and longer.endswith(shorter):
            extra = longer[:-len(shorter)]
            if not re.search(r"上|下|中|番外|特别|特辑|篇|版|季|剧场|合集", extra):
                return 0.93              # 旧名是更长名字的结尾（主标题在前、副标题在后）
    return 0.0


def name_similarity(a0: str, b0: str, loose: bool = False) -> float:
    """两个剧名有多像。找回改名后的文件、合并重复条目都用它。

    loose 保留给调用方表达「原文件已不在、找得宽一点」，规则本身不区分。
    """
    a, b = normalize_title(a0), normalize_title(b0)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    score = _same_series_score(a0, b0)
    if score:
        return score
    return difflib.SequenceMatcher(None, a, b).ratio()


def score_title(needle: str, hay: str) -> float:
    """剧名相似度：先按「基名 + 版本标记」比，再退回字面包含/相似度。"""
    a_raw = normalize_title(strip_season(needle))
    b_raw = normalize_title(strip_season(hay))
    if not a_raw or not b_raw:
        return 0.0
    if a_raw == b_raw:
        # 分隔符/括号差异（剧名-bb 与 剧名bb、剧名（aa）与 剧名-aa）在这里就已经相等
        return 1.0
    a_base, a_tag = split_title_tag(needle)
    b_base, b_tag = split_title_tag(hay)
    a_b, b_b = normalize_title(a_base), normalize_title(b_base)
    a_t, b_t = normalize_title(a_tag), normalize_title(b_tag)
    if a_b and a_b == b_b:
        if a_t and b_t:
            return 1.0 if a_t == b_t else 0.3   # 版本标记不同 = 另一版，绝不合并
        if not a_t and not b_t:
            return 1.0
        return 0.9                              # 一方没写版本标记：当作默认版，建议核对
    # 一方包含另一方时，多出来的必须是无关紧要的字（如「·第2季」已被剥掉）。
    # 「上篇 / 下篇 / 番外 / 版 / 篇」这类是另一部作品，绝不能算同一部。
    same = _same_series_score(strip_season(needle), strip_season(hay))
    if same:
        return same                      # 主标题/副标题两种写法、只差一个「版」字
    if a_raw in b_raw or b_raw in a_raw:
        extra = b_raw.replace(a_raw, "") if a_raw in b_raw else a_raw.replace(b_raw, "")
        if len(extra) <= 1 and not re.search(
                r"上|下|中|番外|特别|特辑|篇|版|季|剧场|合集", extra):
            return 0.9
        return 0.4
    return difflib.SequenceMatcher(None, a_raw, b_raw).ratio()


# 候选表「相似度」的季号折扣：同一部剧、季对不上时不能还给 1.00。
# 以前这列直接调 `score_title`，而它一进门就 `strip_season`，于是「爱情公寓」搜到
# 「爱情公寓 第三季」也是 1.00——用户看到一列全是 1.00，等于这列没有信息。
SEASON_GAP_MIXED = 0.85      # 一边写了季、另一边没写（多半不是同一季）
SEASON_GAP_DIFF = 0.75       # 两边都写了季，但季号不同
SEASON_GAP_EDITION = 0.85    # 季号一致、但全名多了「特别篇 /（黄果版）」这类版本标记


def season_gap_factor(typed: str, title: str) -> float:
    """季号对不上的折扣系数。两边都没写季 = 同一季（1.0）。"""
    a, b = season_from_name(typed), season_from_name(title)
    if a == b:
        return 1.0
    if a and b:
        return SEASON_GAP_DIFF
    return SEASON_GAP_MIXED


def score_candidate(typed: str, title: str) -> float:
    """添加条目候选表里显示的相似度（与引擎匹配用的 `score_title` 分开）。

    口径：
    - 同名（含基名/版本写法差异）= **1.00**；
    - 同一部剧、一边写季一边没写 = **0.85**（`爱情公寓` vs `爱情公寓 第三季`）；
    - 两边都写季但季号不同 = **0.75**（`爱情公寓 第二季` vs `爱情公寓 第三季`）；
    - 季号一致、但名字多了「特别篇（未删减版）」「（黄果版）」这类标记 = **0.85**
      （同一部剧的另一个版本，不能再算"同名"）；
    - 无关片名 = 走字面相似度，实测 < 0.60（`爱情公寓` vs `武林外传` = 0.00）。

    只给候选表用：引擎侧 `match_items` / `find_similar_item` 仍用 `score_title`，
    那边是"是不是同一部"的判定，不显示分数，不能被季号折扣带偏。
    """
    base = score_title(typed, title)
    if base <= 0:
        return 0.0
    gap = season_gap_factor(typed, title)
    if gap == 1.0 and normalize_title(typed) != normalize_title(title):
        # 季号一致、全名却不一样：看是不是「同一部剧多挂了几个字」
        # （特别篇 / 未删减版 / （黄果版）/ 第二季写成"2"…）。
        # 基名互为前缀 = 同一部剧的另一个版本 → 不能算同名，给 0.85。
        b_t = normalize_title(strip_season(typed))
        b_s = normalize_title(strip_season(title))
        if b_t and b_s and (b_t == b_s or b_t.startswith(b_s) or b_s.startswith(b_t)):
            return round(min(1.0, max(base, SEASON_GAP_EDITION)), 4)
    return round(base * gap, 4)


def match_queries(name: str) -> list[str]:
    """站内搜索的关键词候选：先用全名，搜不到再退一步去掉版本后缀。

    站内搜索对「人妻猎人51版」这种全名常常一个结果都不返回，
    但搜「人妻猎人」能返回「人妻猎人（51版）」——正是要的那一条。
    """
    base = (strip_season(name) or name or "").strip()
    out: list[str] = []
    if base:
        out.append(base)
    shorter = re.sub(r"[\d一二三四五六七八九十]+版$", "", base).strip(" -_·：:")
    if shorter and shorter != base and len(shorter) >= 3 and shorter not in out:
        out.append(shorter)
    # 文字版名（黄果版 / 无码版）：站内标题常写成「剧名（黄果版）」，用基名搜才搜得到
    base2, tag2 = split_title_tag(base)
    if tag2 and base2 != base and len(base2) >= 3 and base2 not in out:
        out.append(base2)
    # 站内搜索对带冒号的全名常常一条都不返回（搜「神王：淫座」0 条，搜「神王」就有），
    # 所以把「主标题：副标题」拆开再各搜一次
    for part in re.split(r"[：:·|｜]", base):
        part = part.strip(" -_·:：")
        if len(part) >= 2 and part not in out:
            out.append(part)
    return out


def _title_base(name: str) -> str:
    """条目的「基名」，用来判断清单里哪些条目属于同一系列。"""
    base, _tag = split_title_tag(name)
    return normalize_title(base or name)


def _refresh_existing_sources(cfg: dict, items: list[dict], log: Callable,
                              workers: int = 3, persist: bool = True) -> int:
    """给已经绑好主源的条目刷新候选源（不动主源，只记其他源地址）。"""
    exist = [i for i in items if i.get("kind") != "telegram" and i.get("url")]
    if not exist:
        return 0
    log("")
    log(f"刷新候选源：{len(exist)} 条…")
    lock = threading.Lock()
    done = [0]

    def _one(it: dict) -> None:
        with contextlib.suppress(Exception):
            refresh_sources(it, cfg)
        with lock:
            done[0] += 1

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        list(pool.map(_one, exist))
    extra = sum(1 for i in exist if i.get("sources"))
    log(f"  完成：{extra} 条找到了同一部剧的其他源")
    if persist:
        save_config(cfg, keep_disk_settings=True)
    return extra


def normalize_chat_ref(raw: str) -> str:
    """把用户填的频道写法统一成 tgsearch 认得的样子。

    认这几种：`@用户名`、纯用户名、`t.me/xxx`、`https://t.me/xxx`、
    `t.me/c/123/456`（私有群消息链接 → -100123）、数字 ID（含 -100…）。
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"^https?://", "", s, flags=re.I).strip().rstrip("/")
    low = s.lower()
    if low.startswith("telegram.me/"):
        s = "t.me/" + s[len("telegram.me/"):]
        low = s.lower()
    if low.startswith("t.me/"):
        tail = s[5:]
        m = re.fullmatch(r"c/(\d+)(?:/\d+)?", tail, flags=re.I)
        if m:
            return "-100" + m.group(1)      # 私有群的 t.me/c 链接换成内部 ID
        m = re.fullmatch(r"s/(\d+)", tail, flags=re.I)
        if m:
            return "-100" + m.group(1)      # 频道消息短链
        return "t.me/" + tail
    if s.startswith("@"):
        return s
    if re.fullmatch(r"-?\d+", s):
        return s
    if re.fullmatch(r"[A-Za-z0-9_]{3,64}", s):
        return "@" + s                      # 纯用户名补 @
    return s


def find_local_movie(name: str, cfg: dict,
                     say: Optional[Callable] = None) -> Optional[dict]:
    """成片库里有没有同一部剧、同一季的旧成片（有就带上路径和集数，接着往后续集）。

    季号必须一致：第 2 季不能认第 1 季的成片。认错了会把第 1 季的 15 集当成
    第 2 季的进度，而第 2 季源上只有 12 集 → 永远判「已最新」，再也下不来。
    """
    library = Path(cfg["settings"].get("library_dir") or "")
    if not library.exists():
        return None
    want_season = season_from_name(name or "") or 1
    best = None
    for row in scan_library(library):
        if int(row.get("season") or 1) != want_season:
            continue
        score = score_title(name, row["name"])
        if score >= 0.86 and (best is None or score > best["score"]):
            best = dict(row, score=score)
    if best and say:
        say(f"  成片库里有：{best['name']}（到第 {best['end']} 集）")
    return best


def detach_wrong_season_items(cfg: dict, log: Optional[Callable] = None) -> list[dict]:
    """把「条目是第 N 季、旧成片却是别的季」这种错绑断开。

    早期版本点「接着往后续集」不校验季号：第 2 季条目会被绑到第 1 季的成片，
    have_upto 直接取第 1 季的 15 集；检查时第 2 季源上只有 12 集，于是永远
    「已最新」，第二季一集都下不来。断开后本地归 0，重新追自己的集。
    """
    fixed: list[dict] = []
    for item in cfg.get("items") or []:
        raw = str(item.get("merged_file") or "")
        if not raw:
            continue
        try:
            info = parse_merged_file(Path(raw))
        except Exception:      # noqa: BLE001
            continue
        if not info:
            continue
        item_season = int(item.get("season") or 1)
        file_season = int(info.get("season") or 1)
        if file_season == item_season:
            continue
        old = Path(raw).name
        item["merged_file"] = ""
        item["output_dir"] = ""
        item["have_upto"] = 0
        item["note"] = (f"原成片 {old} 是第 {file_season} 季，本条是第 {item_season} 季，"
                        f"已断开（从第 0 集重新追）")
        fixed.append(item)
        if log:
            log(f"  {item.get('name')}：成片 {old} 属第 {file_season} 季，"
                f"不是本条的第 {item_season} 季，已断开")
    return fixed


def _tg_only_chat_hits(hits: list[dict], chan: dict) -> list[dict]:
    """只留「确实属于这个频道」的命中。

    `-chat` 搜一个频道本来只该返回它自己的消息，但跨会话和单频道混跑、或者
    会话 ID 认错的时候会掺进别人的帖子——掺进来就会把别的剧的集数算到这部剧头上。
    """
    want_cid = int(chan.get("chat_id") or 0)
    want_ref = str(chan.get("chat") or "")
    out: list[dict] = []
    for h in hits or []:
        if not isinstance(h, dict):
            continue
        try:
            cid = int(h.get("chatId") or 0)
        except (TypeError, ValueError):
            cid = 0
        ref = _tg_chat_ref(h)
        if (want_cid and cid == want_cid) or (want_ref and ref and ref == want_ref):
            out.append(h)
    return out


def _tg_probe_channels(channels: list[dict], title: str, cfg: dict,
                       say: Callable, query_limit: int = 2) -> list[dict]:
    """把给定频道逐个搜一遍，返回**真的有这部剧**的频道（带集数表）。

    搜之前先把 (频道, 关键词) 全塞进一个 tgsearch 进程批量跑（会话库只能一个进程开），
    逐条取的时候命中内存缓存，N 个频道不会变成 N×8 秒。
    """
    limit = max(10, min(100, int(cfg["settings"].get("telegram_search_limit") or 100)))
    seconds = int(cfg["settings"].get("telegram_search_timeout") or 60)
    # 单频道首屏没认出来时最多往下翻几页：与全局搜共用同一个设置项，
    # 1 = 不续翻（跟 v1.15.18 以前完全一样），默认 2。
    max_rounds = max(1, min(4, int(cfg["settings"].get("telegram_search_pages") or 2)))
    queries = _tg_queries(title)[:max(1, int(query_limit))]
    if not queries:
        return []
    todo = [(str(c.get("chat") or ""), q) for c in channels for q in queries]
    with contextlib.suppress(Exception):
        tg_prefetch_searches(todo, cfg, say, jobs=3)

    out: list[dict] = []
    for chan in channels:
        ref = str(chan.get("chat") or "").strip()
        if not ref:
            continue
        eps: dict[int, dict] = {}
        hit_title = ""
        pending: list[dict] = []
        for q in queries:
            try:
                page = _tg_search(ref, q, cfg, limit, seconds)
            except Exception as exc:      # noqa: BLE001 - 单个频道搜不了不影响别的
                say(f"    {chan.get('title') or ref} 搜不了：{exc}")
                break
            if isinstance(page.get("chatId"), int) and page["chatId"]:
                chan["chat_id"] = int(page["chatId"])
            # 首屏认不出就带游标续翻（v1.15.19）：上游 v0.5.2 的 `-pages/-cursor`
            # 在单频道模式同样生效（真机实测：第一页 100 条、带着 `0|chatId|chat|offsetId`
            # 再搜回来 50 条且与第一页零重叠）。翻页只在这一页没找到这部剧时发生，
            # 所以绝大多数条目仍是一次搜索；上限共用 `telegram_search_pages`。
            best: Optional[tuple[str, dict]] = None
            rounds = 0
            while True:
                rounds += 1
                hits = _tg_only_chat_hits(page.get("hits") or [], chan)
                if hits:
                    # 同一个频道里常常有好几部名字相近的剧（A / A黄果版 / A第二季），
                    # 这里只取「正文剧名跟条目名最像」的那一组，不把别的剧的集数并进来。
                    for _key, group in _tg_group_hits(hits, title).items():
                        # 集号冲突待人工的只收「就是这部剧」那一组，别把别的剧的冲突算进来
                        if group.get("pending") and _tg_title_score(group["title"], title) >= 0.6:
                            pending.extend(group["pending"])
                        if not group["eps"]:
                            continue
                        score = _tg_title_score(group["title"], title)
                        if best is None or score > best[0]:
                            best = (score, group)
                if best is not None or rounds >= max_rounds:
                    break
                cursor, more = _tg_page_next(page)
                if not more or not cursor:
                    break
                try:
                    # 续翻结果不进 (频道, 关键词) 内存缓存，否则下一次还拿第一页。
                    with _TGSEARCH_LOCK:
                        page = _tg_search_once(ref, q, cfg, limit, seconds,
                                               pages=1, cursor=cursor)
                except Exception as exc:      # noqa: BLE001
                    say(f"    {chan.get('title') or ref} 续翻失败（已有结果照用）：{exc}")
                    break
            if best is None:
                continue
            found, ht = best[1]["eps"], best[1]["title"]
            _tg_merge_eps(eps, found)
            hit_title = hit_title or ht
            break
        if not eps:
            if pending:
                say(f"    {chan.get('title') or ref}：{len(pending)} 条集号冲突待人工，"
                    f"没有可用的集数（原成片不动）")
            continue
        score = _tg_title_score(hit_title or title, title)
        if score < 0.6:
            say(f"    {chan.get('title') or ref}：搜到的是别的剧（正文写「{hit_title}」），不算")
            continue
        out.append({**chan, "eps": eps, "hit_title": hit_title or title, "score": score,
                    "pending": pending})
    out.sort(key=lambda c: (-float(c["score"]), -max(c["eps"])))
    return out


def _tg_all_channels(title: str, cfg: dict, say: Callable,
                     max_channels: int = 4,
                     seeds: Optional[list[dict]] = None) -> list[dict]:
    """**不指定频道**时：先全局搜出「哪些频道提过这部剧」，再逐个频道核实并取集数。

    返回按（正文剧名相似度、集数）排好序的频道表，每条带自己的 `eps` 集数表。
    全局搜索走 `-kind media`（v1.15.10），否则头部一页全是刷屏频道的文字/图片帖。

    首屏认不出就续翻（2026-12-31）：tgsearch 返回 `nextCursor`，带它再搜就是接着往
    下翻页，不再受第一页条数限制。只有「搜出来的频道核实后都没有这部剧的集数」才翻，
    所以绝大多数条目仍是一次搜索就结束，多花的只是搜不到时的第二轮。默认最多 2 轮，
    设置项 `telegram_search_pages` 可调 1（关掉续翻）到 4。
    """
    seeds = list(seeds or [])
    if seeds:
        return _tg_probe_channels(seeds, title, cfg, say)
    limit = max(10, min(100, int(cfg["settings"].get("telegram_search_limit") or 100)))
    seconds = int(cfg["settings"].get("telegram_search_timeout") or 60)
    queries = _tg_queries(title)[:2]
    if not queries:
        return []
    max_pages = max(1, min(4, int(cfg["settings"].get("telegram_search_pages") or 2)))
    with contextlib.suppress(Exception):
        tg_prefetch_searches([("", q) for q in queries], cfg, say, jobs=2)

    buckets: dict[int, dict] = {}
    cursors: dict[str, str] = {q: "" for q in queries}
    # v1.15.13（A-001 契约）：`hasMore=false` 就是「到底了」，必须**立刻停**，
    # 不许拿一个残留游标接着翻。契约写明 hasMore=false ⇒ nextCursor 为空串，
    # 但上游真犯规（给了非空游标）时下游也不能跟着空转——所以这儿单独记一个
    # `more`，游标只当「还有下一页时怎么走」，当不当停由 hasMore 说了算。
    more: dict[str, bool] = {q: True for q in queries}
    found: list[dict] = []
    said_empty = False
    failed = False
    round_no = 0
    while round_no < max_pages:
        round_no += 1
        searched = False
        for q in queries:
            cursor = "" if round_no == 1 else cursors.get(q, "")
            if round_no > 1 and (not cursor or not more.get(q, True)):
                continue
            try:
                if round_no == 1:
                    page = _tg_search("", q, cfg, limit, seconds)
                else:
                    # 翻页结果不进内存缓存：缓存键是 (频道, 关键词)，续翻换页得绕开它，
                    # 否则拿回的还是第一页。
                    with _TGSEARCH_LOCK:
                        page = _tg_search_once("", q, cfg, limit, seconds,
                                               pages=1, cursor=cursor)
            except Exception as exc:      # noqa: BLE001
                say(f"    全局搜「{q}」失败：{exc}")
                failed = True
                break
            searched = True
            # v1.15.19：游标与「要不要接着翻」统一交给 `_tg_page_next` 判，
            # 全局与单频道同一套口径（hasMore=false 即停、空游标不重试）。
            cursors[q], more[q] = _tg_page_next(page)
            for hit in page.get("hits") or []:
                if not isinstance(hit, dict):
                    continue
                try:
                    cid = int(hit.get("chatId") or 0)
                except (TypeError, ValueError):
                    cid = 0
                ref = _tg_chat_ref(hit)
                if not cid or not ref:
                    continue
                slot = buckets.setdefault(cid, {"chat": ref, "chat_id": cid,
                                                "title": str(hit.get("chatTitle") or ref),
                                                "hits": 0})
                slot["hits"] += 1
        if not searched:
            break
        cand = sorted(buckets.values(), key=lambda c: -int(c["hits"]))[:max(1, max_channels)]
        if not cand:
            if not said_empty:
                say(f"    全部会话里没搜到「{queries[0]}」")
                said_empty = True
        else:
            if round_no == 1:
                say(f"    全局搜到 {len(buckets)} 个频道提过这部剧，逐个核实前 {len(cand)} 个…")
            found = _tg_probe_channels(cand, title, cfg, say)
            if found:
                return found
            if round_no == 1:
                say(f"    这 {len(cand)} 个频道都没有它的集数")
        if not any(more.get(q, True) and cursors.get(q) for q in queries):
            # 三条兼容里的第③条：hasMore=false 就算到底（哪怕上游犯规留了游标），
            # 没游标也别拿空串去重试——空游标重试等于把第一页再搜一遍，纯空转。
            break
        if round_no == 1:
            say("    按游标往下多翻一页再核实…")
    if not found and buckets and failed:
        # 走到这里说明中途搜失败了：手里已有的频道还是核实一遍，别白丢。
        found = _tg_probe_channels(
            sorted(buckets.values(), key=lambda c: -int(c["hits"]))[:max(1, max_channels)],
            title, cfg, say)
    if not found and not said_empty:
        say(f"    全部会话里没搜到「{queries[0]}」")
    return found


def _tg_merge_channel_eps(channels: list[dict]) -> dict[int, dict]:
    """把多个频道的集数表并成一张：同一集谁排前面用谁的（频道已按相似度排过）。

    每条记录补上 `chat / chat_id / chat_title`，下载时按这张表回各自频道去取。
    """
    merged: dict[int, dict] = {}
    for chan in channels:
        for ep, rec in (chan.get("eps") or {}).items():
            if ep in merged:
                continue
            item_rec = dict(rec)
            item_rec["chat"] = chan.get("chat") or ""
            item_rec["chat_id"] = int(chan.get("chat_id") or 0)
            item_rec["chat_title"] = chan.get("title") or ""
            merged[int(ep)] = item_rec
    return merged


def _tg_channel_span(chan: dict) -> str:
    """一句频道的覆盖范围：「1–3 集」「2、5 集」。"""
    eps = sorted(int(e) for e in (chan.get("eps") or {}))
    if not eps:
        return "0 集"
    if len(eps) == 1:
        return f"仅第 {eps[0]} 集"
    return f"第 {eps[0]}–{eps[-1]} 集"


def _tg_search_candidates(chat: str, name: str, cfg: dict, say: Callable,
                          max_candidates: int = 8, query_limit: int = 4) -> list[dict]:
    """在指定频道里按剧名搜，把命中的**每一部**都列成候选（不是只留一条）。

    一个词常常同时命中部剧，或者同一部的正式版和「…黄果版」；只返回第一条的话
    用户就只看到一个候选、没法挑。这里按正文剧名分组，每组一条候选、带集数区间。
    关键词先用全名，搜不到再逐级去尾巴；几条一起塞进同一 tgsearch 进程并发跑
    （会话库只能被一个进程打开，并发只能在进程内做）。
    """
    limit = int(cfg["settings"].get("telegram_search_limit") or 100)
    seconds = int(cfg["settings"].get("telegram_search_timeout") or 60)
    queries = _tg_queries(name)[:max(1, int(query_limit))]
    if not queries:
        return []
    global_mode = _tg_is_global(chat)
    if global_mode:
        say(f"  没填频道：在全部 Telegram 会话里搜「{queries[0]}」…")
    else:
        say(f"  在 Telegram 频道 {chat} 里搜「{queries[0]}」…")
    with contextlib.suppress(Exception):
        tg_prefetch_searches([("" if global_mode else chat, q) for q in queries],
                             cfg, say, jobs=3)

    if global_mode:
        # 没填频道 = 不限频道：不按频道各出一条候选，而是把所有提过这部剧的频道都搜一遍，
        # 按集数并成**一条**候选（每集记住来自哪个频道），用户看到的是完整剧集，不是碎片。
        channels = _tg_all_channels(name, cfg, say, max_channels=4)
        if not channels:
            return []
        merged_eps = _tg_merge_channel_eps(channels)
        eps = sorted(merged_eps)
        span = (f"{eps[0]}–{eps[-1]} 集" if eps and eps[0] != eps[-1]
                else (f"仅第 {eps[0]} 集" if eps else "0 集"))
        coverage = "、".join(f"{c['title']}（{_tg_channel_span(c)}）" for c in channels)
        say(f"    并成 1 条：{len(channels)} 个频道合计到第 {max(eps)} 集")
        return [{
            "kind": "telegram", "chat": "", "chat_id": 0,
            "chats": [{"chat": c["chat"], "chat_id": int(c["chat_id"] or 0),
                       "title": c["title"]} for c in channels],
            "chat_title": f"{len(channels)} 个频道合并",
            "query": queries[0], "title": channels[0]["hit_title"], "url": "",
            "latest": max(eps), "episodes": len(eps),
            "score": float(channels[0]["score"]),
            "source_label": "Telegram",
            "detail": f"{coverage}｜合计 {span}（命中 {len(merged_eps)} 集）",
        }][:max_candidates]

    merged: dict[str, dict] = {}
    for query in queries:
        try:
            page = _tg_search(chat, query, cfg, limit, seconds)
        except Exception as exc:      # noqa: BLE001
            say(f"    搜不了：{exc}")
            break
        hits = page.get("hits") or []
        if not hits:
            continue
        page_title = str(page.get("chatTitle") or chat)
        page_id = page.get("chatId") or ""
        groups_iter = [(key, group, chat, page_title, page_id)
                       for key, group in _tg_group_hits(hits, name).items()]
        for key, group, ref, g_chat_title, g_chat_id in groups_iter:
            if not group["eps"]:
                continue
            slot = merged.setdefault(key, {"title": group["title"], "eps": {},
                                           "query": query, "hits": 0,
                                           "chat": ref, "chat_title": g_chat_title,
                                           "chat_id": g_chat_id})
            _tg_merge_eps(slot["eps"], group["eps"])
            slot["hits"] += int(group.get("hits") or 0)
            if _tg_title_score(group["title"], name) > _tg_title_score(slot["title"], name):
                slot["title"] = group["title"]
        # 已经有名字完全对得上的，就不必再换词（换词是为了兜小编写错字，不是找更多版本）
        if any(_tg_title_score(g["title"], name) >= 0.86 for g in merged.values()):
            break

    out: list[dict] = []
    for group in merged.values():
        eps = sorted(group["eps"])
        if not eps:
            continue
        score = _tg_title_score(group["title"], name)
        if score < 0.6:
            continue
        span = f"{eps[0]}–{eps[-1]} 集" if eps[0] != eps[-1] else f"仅第 {eps[0]} 集"
        out.append({
            "kind": "telegram", "chat": group["chat"], "chat_title": group["chat_title"],
            "chat_id": group["chat_id"], "query": group["query"],
            "title": group["title"], "url": "",
            "latest": max(eps), "episodes": len(eps), "score": score,
            "source_label": "Telegram",
            "detail": f"{group['chat_title']}｜{span}（命中 {int(group['hits'])} 条）",
        })
    out.sort(key=lambda c: (-float(c["score"]), -int(c["latest"])))
    if len(out) > 1:
        say(f"    频道里有 {len(out)} 部相近的，逐条列出来自己挑")
    return out[:max_candidates]


def _tg_search_name(chat: str, name: str, cfg: dict,
                    say: Callable) -> Optional[dict]:
    """在指定频道里按剧名搜，返回最像的一条（内部走多候选，取第一条）。"""
    cands = _tg_search_candidates(chat, name, cfg, say, max_candidates=1)
    if not cands:
        return None
    top = cands[0]
    say(f"    {top['chat_title']} 里有「{top['title']}」，到第 {top['latest']} 集")
    return top


def smart_search(title: str, cfg: dict, log: Optional[Callable] = None,
                 max_candidates: int = 8, mode: str = "auto",
                 chat: str = "") -> dict:
    """只给一个剧名，把「这部剧在哪儿」找出来。添加条目时就靠它。

    mode 决定去哪个资源库找：
      `juhe`      —— 只搜聚合影库（默认，多片源一起搜）；
      `telegram`  —— 只搜用户填的那个频道（`chat`，ID 或用户名都行）；
      `auto`      —— 影库优先，一条像的都没有再去清单里已追的频道兜底。

    1. 聚合影库搜全部片源：快（1 秒级），命中率高；
    2. Telegram 只搜指定频道，或 auto 下搜清单里已有的频道（几十个频道逐个搜会被限速）；
    3. 顺手在成片目录里找有没有同名旧成片：认出来才能接着往后续集。

    返回 {"title", "candidates": [...], "local": {...}|None, "notes": [...]}
    """
    say = log or (lambda _m: None)
    name = str(title or "").strip()
    out: dict = {"title": name, "candidates": [], "local": None, "notes": [],
                 "mode": (mode or "auto").lower(), "chat": ""}
    if not name:
        out["notes"].append("先填剧名")
        return out
    mode = out["mode"]

    # 选了 Telegram：只搜 Telegram，不去影库；频道可以留空 = 在全部会话里搜
    if mode == "telegram":
        chat_ref = normalize_chat_ref(chat)
        out["chat"] = chat_ref
        cands = _tg_search_candidates(chat_ref, name, cfg, say,
                                      max_candidates=max_candidates)
        if cands:
            out["candidates"].extend(cands)
        elif chat_ref:
            out["notes"].append(f"{chat_ref} 里没搜到「{name}」")
        else:
            out["notes"].append(f"全部会话里没搜到「{name}」的集数，填个频道再试")
        out["local"] = find_local_movie(name, cfg, say)
        return out

    # 1) 聚合影库（柚子 + 野果，以及以后接进来的源）
    catalog = None
    try:
        catalog = juhe_catalog()
    except Exception as exc:      # noqa: BLE001 - 影库挂了还可以走 Telegram
        out["notes"].append(f"聚合影库加载失败：{exc}")
    if catalog is not None:
        seen: set[tuple[str, str]] = set()
        found: list[tuple[float, float, object, object]] = []
        for query in match_queries(name):
            say(f"  在聚合影库搜「{query}」…")
            best_here = 0.0
            for page_no in (1, 2, 3):
                try:
                    pages = catalog.search_all(query, page=page_no)
                except Exception as exc:      # noqa: BLE001
                    say(f"    搜索失败：{exc}")
                    break
                total_pages = 1
                for source, page, error in pages:
                    if error:
                        continue
                    total_pages = max(total_pages, int(getattr(page, "pages", 1) or 1))
                    for section in page.sections:
                        for entry in section.items:
                            # 展示分只认「剧名 + 季」的口径（同一部不同季要明显掉档）；
                            # 柚子 +0.005 只用来给同分排序，**不进**给用户看的分数
                            display = score_candidate(name, entry.title)
                            rank = display + (0.005 if source.id == "youzi" else 0.0)
                            best_here = max(best_here, rank)
                            key = (source.id, normalize_series_url(entry.url) or str(entry.url))
                            if key in seen:
                                continue
                            seen.add(key)
                            found.append((rank, display, entry, source))
                if best_here >= 0.86 or page_no >= total_pages:
                    break
            if best_here >= 0.99:
                break
        found.sort(key=lambda x: x[0], reverse=True)
        for _rank, display, entry, source in found:
            if display < 0.80 or len(out["candidates"]) >= max_candidates:
                break
            site = site_of_url(entry.url)
            out["candidates"].append({
                "kind": "youzi", "source": source.id,
                "source_label": SRC_LABELS.get(source.id, source.id),
                "title": entry.title,
                "url": normalize_series_url(entry.url) or str(entry.url),
                # 「来源」= 哪个片源品牌；「站点」= 这部剧真实落在哪个域名/哪一页（不重复）
                "score": display, "detail": site or SRC_LABELS.get(source.id, source.id),
                "site": site,
            })
        if not out["candidates"]:
            out["notes"].append(f"聚合影库没有「{name}」")
        else:
            # 结果表里要能直接看到集数：每部多读一次剧集页（读不到就留「—」）
            _juhe_annotate_counts(out["candidates"], catalog, say, name=name)
            say(f"  聚合影库找到 {len(out['candidates'])} 条相近的")

    # 2) 兜底：只有 auto 才去清单里已追的频道搜（选了「聚合影库」就只查影库，不越界）
    if mode != "juhe" and not out["candidates"]:
        chats: list[str] = []
        for it in cfg.get("items") or []:
            if it.get("kind") == "telegram":
                chat = str(it.get("telegram_chat") or "").strip()
                if chat and chat not in chats:
                    chats.append(chat)
        if not chats:
            out["notes"].append("清单里还没有 Telegram 频道，没法去那边兜底")
        else:
            say(f"  去 {len(chats)} 个 Telegram 频道里搜…")
            tg_hits: list[dict] = []
            for chat in chats[:6]:
                try:
                    # 兜底只搜全名（关键词别铺太开，几十个频道会慢），但命中的每部都列出来
                    cands = _tg_search_candidates(chat, name, cfg, say,
                                                  max_candidates=2, query_limit=1)
                except Exception as exc:      # noqa: BLE001 - 单个频道失败不影响别的
                    say(f"    {chat} 搜不了：{exc}")
                    continue
                for cand in cands:
                    tg_hits.append(cand)
                    say(f"    {cand['chat_title']} 里有「{cand['title']}」，"
                        f"到第 {cand['latest']} 集")
            # 几个频道都搜完再排：同一个剧名在不同频道里可能是两条不同的线，
            # 挑最像的排前面，但都留给用户看一眼再决定（不替他猜）
            tg_hits.sort(key=lambda c: (-float(c["score"]), -int(c.get("latest") or 0)))
            out["candidates"].extend(tg_hits[:6])
            if not tg_hits:
                out["notes"].append("Telegram 那几个频道里也没搜到")

    # 3) 成片库里有没有同名旧成片（有的话带上路径和集数，接着往后续）
    out["local"] = find_local_movie(name, cfg, say)

    return out


def match_items(cfg: dict, log: Callable, progress: Optional[Callable] = None,
                threshold: float = 0.86, persist: bool = True,
                workers: int = 3) -> int:
    """自动匹配剧集页：先把候选全收集起来打分，再做「一个条目只认一个地址」的分配。

    这样「剧名」这种不写版本标记的候选不会被版本 aa 和 bb 同时抢走，
    也不会出现两个本地条目追同一部、把内容混进同一个成片。
    落定后还会把同一部剧在其他源上的地址存进候选池，检查时谁的集数最全用谁。
    """
    catalog = juhe_catalog()
    items = cfg["items"]
    targets = [i for i in items if i.get("kind") == "youzi" and not i.get("url")]
    # Telegram 条目也搜一遍：聚合影库有这部剧时至少提示出来，方便改用按源追更
    tg_targets = [i for i in items if i.get("kind") == "telegram" and not i.get("url")]
    targets = targets + tg_targets
    if not targets:
        _refresh_existing_sources(cfg, items, log, workers, persist)
        return 0
    log_lock = threading.Lock()

    def slog(msg: str = "") -> None:
        with log_lock:
            log(msg)

    def collect(item: dict) -> tuple[dict, list[tuple[float, object, object]]]:
        name = strip_season(item["name"]) or item["name"]
        want_season = int(item.get("season") or 0)
        found: list[tuple[float, object, object]] = []
        for query in match_queries(name):
            slog(f"  搜索「{query}」…")
            best_here = 0.0
            for page_no in (1, 2, 3):
                try:
                    # 搜全部已启用片源（柚子 + 野果）；柚子链路验证最久，平分时略优先
                    pages = catalog.search_all(query, page=page_no)
                except Exception as exc:  # noqa: BLE001
                    slog(f"    搜索失败：{exc}")
                    break
                total_pages = 1
                for source, page, error in pages:
                    if error:
                        continue
                    total_pages = max(total_pages, int(getattr(page, "pages", 1) or 1))
                    for section in page.sections:
                        for entry in section.items:
                            score = score_title(name, entry.title)
                            title_season = season_from_name(entry.title)
                            if want_season and title_season:
                                score += 0.04 if title_season == want_season else -0.08
                            if source.id == "youzi":
                                score += 0.005
                            score = round(score, 4)
                            best_here = max(best_here, score)
                            found.append((score, entry, source))
                # 第一页就有够像的，或者已经到最后一页，就不再往下翻
                if best_here >= 0.86 or page_no >= total_pages:
                    break
            if best_here >= 0.99:
                break
        return item, found

    total = len(targets)
    done = 0
    pairs: list[tuple[float, dict, object, object]] = []
    best_of: dict[str, float] = {}
    if int(workers) > 1 and total >= 4:
        with concurrent.futures.ThreadPoolExecutor(max_workers=int(workers)) as pool:
            futures = [pool.submit(collect, t) for t in targets]
            for fut in concurrent.futures.as_completed(futures):
                item, found = fut.result()
                pairs.extend((s, item, e, src) for s, e, src in found)
                if found:
                    best_of[item["id"]] = max(best_of.get(item["id"], 0.0),
                                              max(s for s, _e, _s in found))
                done += 1
                if progress:
                    progress(done / total, f"匹配 {done}/{total}")
    else:
        for t in targets:
            item, found = collect(t)
            pairs.extend((s, item, e, src) for s, e, src in found)
            if found:
                best_of[item["id"]] = max(s for s, _e, _s in found)
            done += 1
            if progress:
                progress(done / total, f"匹配 {done}/{total}")
            slog(f"  已处理 {done}/{total}")

    pairs.sort(key=lambda x: x[0], reverse=True)
    # 按条目归并候选，用于给匹配成功的条目攒「同剧的其他源」
    by_item: dict[str, list[tuple[float, object, object]]] = {}
    for score, item, entry, source in pairs:
        by_item.setdefault(item["id"], []).append((score, entry, source))
    assigned: dict[str, tuple[float, object, object]] = {}
    used_urls: set[tuple[str, str]] = set()
    for score, item, entry, source in pairs:
        if score < threshold:
            break
        if item["id"] in assigned:
            continue
        key = (source.id, normalize_series_url(entry.url) or str(entry.url))
        if key in used_urls:
            continue
        if item.get("kind") == "telegram":
            continue                     # 频道条目只做提示，不抢地址、不改来源类型
        assigned[item["id"]] = (score, entry, source)
        used_urls.add(key)

    # Telegram 条目：聚合影库里有这部剧就写在备注里，改不改来源由用户决定
    for item in tg_targets:
        cand = [(s, e, src) for s, e, src in by_item.get(item["id"], []) if s >= 0.95]
        if not cand:
            continue
        cand.sort(key=lambda x: -x[0])
        score, entry, source = cand[0]
        item["note"] = (f"聚合影库也有「{entry.title}」（{source.name}，相似度 {score:.2f}）；"
                        f"想按源追更就把来源类型改成「聚合影库」")
        log(f"    · 频道条目「{item['name']}」在 {source.name} 也有：{entry.title}")

    matched = 0
    for item in targets:
        if item.get("kind") == "telegram":
            continue                     # 上面已经写过提示，别覆盖成「未匹配」
        hit = assigned.get(item["id"])
        if hit:
            score, entry, source = hit
            item["url"] = entry.url
            item["source_id"] = source.id
            # 不改条目名：本地成片名是资产，站点标题只作为对照记下来
            item["source_title"] = entry.title
            need_confirm = score < 0.95
            if need_confirm:
                # 站内没写版本标记时，「默认版」归谁要看同系列还得剩几条：
                # 兄弟们都已各自匹配到别处 → 剩下唯一可能，可以认定；
                # 还有兄弟空着 → 说不清是 aa 还是 bb，先不启用，交给人核对。
                base = _title_base(item.get("name", ""))
                siblings = [o for o in items
                            if o is not item and o.get("kind") == "youzi"
                            and _title_base(o.get("name", "")) == base]
                free = [o for o in siblings if o["id"] not in assigned]
                if free:
                    item["enabled"] = False
                    item["note"] = (f"疑似「{entry.title}」（{source.name}，相似度 {score:.2f}）"
                                    f"，同系列还有 {len(free)} 条没匹配上，默认版归属不确定，"
                                    f"请核对后在界面启用")
                    log(f"    ? 疑似 {entry.title}（{score:.2f}），同系列有歧义，未自动启用")
                    continue
                item["enabled"] = True
                item["note"] = (f"按默认版匹配「{entry.title}」（{source.name}，相似度 {score:.2f}）"
                                f"，建议核对一眼")
                matched += 1
                log(f"    ≈ 默认版 {entry.title}（{score:.2f}）")
                continue
            if not item.get("enabled"):
                item["enabled"] = True
            item["note"] = f"自动匹配到「{entry.title}」（{source.name}，相似度 {score:.2f}）"
            # 同一部剧在其他源上的地址一并记下，检查时谁的集数最全用谁
            alt: list[dict] = []
            seen_keys = {(source.id, normalize_series_url(entry.url) or str(entry.url))}
            for alt_score, alt_entry, alt_source in by_item.get(item["id"], []):
                if alt_score < 0.95:
                    continue
                alt_url = normalize_series_url(alt_entry.url) or str(alt_entry.url)
                alt_key = (alt_source.id, alt_url)
                if alt_key in seen_keys:
                    continue
                seen_keys.add(alt_key)
                alt.append({
                    "source_id": alt_source.id,
                    "source_name": getattr(alt_source, "name", "") or SRC_LABELS.get(alt_source.id, alt_source.id),
                    "url": alt_url,
                    "title": alt_entry.title,
                })
            item["sources"] = alt
            item["sources_at"] = now_text()
            matched += 1
            log(f"    → {entry.title}（{source.name}，{score:.2f}）")
            if alt:
                names = "、".join(a["source_name"] for a in alt)
                log(f"      同剧另有：{names}")
        else:
            top = f"最高 {best_of[item['id']]:.2f}" if best_of.get(item["id"]) else "无结果"
            item["note"] = f"未自动匹配（{top}），请手动填剧集页"
            log(f"    未匹配（{top}）")

    # 已经绑好主源的条目也补一份候选池（不动主源）
    _refresh_existing_sources(cfg, items, log, workers, persist=False)
    if persist:
        save_config(cfg, keep_disk_settings=True)
    return matched
