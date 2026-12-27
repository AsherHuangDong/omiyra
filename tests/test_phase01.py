"""Phase 0.1 数据安全止血的故障注入测试（真实文件操作，不用 py_compile 代替）。

跑法：
    python tests\test_phase01.py

覆盖两组：
A. 合并替换：构建失败 / 自检不通过 / os.replace 失败 / 替换前中断 / 正常替换
   —— 断言任何失败路径下"磁盘上原有的成片都还在"，不允许出现两头空。
B. 清单写入：修订号自增、并发旧快照并集、精确删除条目、锁互斥与降级

所有读写都在 %TEMP% 下的临时目录里做，不碰真实 watchlist.json 和用户的视频。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import updater_core as core  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_phase01_"))
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# ==========================================================================
# A. 合并替换的故障注入
# ==========================================================================
class FakeInfo:
    def __init__(self, path, duration=10.0):
        self.path = str(path)
        self.width = 720
        self.height = 1280
        self.video_codec = "h264"
        self.audio_codec = "aac"
        self.video_duration = duration
        self.duration = duration
        self.real_frames = int(duration * 25)


class FakeMergeCore:
    """替代 VideoMerger 的 merge_core 模块，只模拟与本轮安全修复相关的行为。"""

    def __init__(self, mode: str = "ok", series: str = "测试剧1-2"):
        self.mode = mode
        self.series = series
        self.counter = 0

    # ---- 探测与规格 ----
    def probe(self, path, ffprobe, count_packets=False):
        return FakeInfo(path)

    def select_base_spec(self, infos, unify_canvas=True, canvas_ratio="auto"):
        return {"codec": "h264", "width": 720, "height": 1280, "fps": 25, "force_all": False}

    def needs_reencode(self, info, spec):
        return False, ""

    def normalize_timescales(self, paths, infos, ffmpeg=None, ffprobe=None, cancel_event=None):
        return paths, infos, None, 0

    # ---- 拼接 ----
    def write_concat_list(self, paths, list_path, durations, infos):
        Path(list_path).write_text("ffconcat version 1.0\n", encoding="utf-8")

    def expected_output_duration(self, infos, audio=False):
        return sum(i.duration for i in infos)

    def audio_params_match(self, infos):
        return True

    def build_copy_cmd(self, out, ffmpeg, list_path):
        return ["ffmpeg", str(out)]

    def build_lossless_cmd(self, paths, out, ffmpeg, list_path, infos):
        return ["ffmpeg", str(out)]

    def run_merge(self, cmd, expected, log_path, on_progress, cancel_event):
        if self.mode == "merge_fail":
            return False, "模拟：编码器中途失败"
        Path(cmd[1]).write_bytes(b"NEW-MERGED-" + b"n" * 1024)
        return True, ""

    def wait_file_ready(self, path):
        return None

    def verify_output(self, path, ffprobe, expected, frames,
                      expected_audio_duration=0.0, source_gaps=None):
        if self.mode == "verify_fail":
            return False, "模拟：时长不符"
        return True, "自检通过"

    def collect_source_gaps(self, infos):
        return []

    def parse_episode_number(self, stem):
        import re as _re
        from types import SimpleNamespace
        m = _re.search(r"(\d+)\D*$", str(stem))
        return SimpleNamespace(number=int(m.group(1)) if m else None)

    # ---- 章节与命名 ----
    def build_chapter_list(self, infos, paths):
        return []

    def write_mp4_chapters(self, path, chapters):
        return False

    def build_series_name(self, paths):
        return self.series

    def build_series_parts(self, paths):
        return (self.series, "1-2", "")

    def make_temp_path(self, suffix):
        self.counter += 1
        p = TMP / f"tmp_{self.mode}_{self.counter}{suffix}"
        p.write_text("", encoding="utf-8")
        return str(p)

    def find_binary(self, name, hint=None):
        return str(FFMPEG)


FFMPEG = Path(r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe")
FFPROBE = Path(r"D:\ffmpeg-8.0.1-full_build\bin\ffprobe.exe")


def run_merge_case(mode: str, case_name: str, claim_existing: bool = False):
    """准备一个已有成片的目录，跑一次 merge_incremental，返回现场信息。

    `claim_existing=True` 时先把同名文件登记成"受管"（模拟本程序以前产出的成片），
    这样才能走到「原地覆盖」分支；否则按 P5 规则它属于用户文件，必须让名字。
    """
    work = TMP / f"case_{mode}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    old_file = work / "旧成片1-1.mp4"
    old_file.write_bytes(b"OLD-MOVIE-" + b"o" * 1024)
    new_file = work / "旧成片-2.mp4"
    new_file.write_bytes(b"NEW-EPISODE-" + b"e" * 512)
    # 与 build_series_name 同名的已有文件：修复前会被 unlink 掉，崩溃就永久丢失
    existing = work / "测试剧1-2.mp4"
    existing.write_bytes(b"EXISTING-MOVIE-" + b"x" * 1024)

    # 受管清单与校验结果都写进临时库，绝不碰真机 library.db
    from engine import managed as managed_mod
    from storage import database as db
    db.DB_PATH = TMP / "library_phase01.db"
    if claim_existing:
        managed_mod.mark(existing, kind=managed_mod.OUTPUT, origin="test")

    fake = FakeMergeCore(mode=mode)
    original_merge_core = core.merge_core
    original_replace = os.replace
    # 校验走真 ffprobe 对这两个假 mp4 必然报错；A 组测的是"替换窗口不丢片"，
    # 所以把文件校验打桩成通过（校验本身由 test_p5_files 用真视频覆盖）。
    original_verify = core._verify_output_file
    original_record = core._record_verify
    core._verify_output_file = lambda *a, **k: {
        "ok": True, "status": "OK", "size": 0, "duration": 10.0,
        "sha256": None, "detail": "测试打桩"}
    core._record_verify = lambda *a, **k: None
    core.merge_core = lambda: fake

    def boom_replace(src, dst):
        if str(dst).endswith(".mp4"):
            raise PermissionError("模拟：目标被播放器占用")
        return original_replace(src, dst)

    if mode == "replace_fail":
        os.replace = boom_replace
    if mode == "abort_before_replace":
        def abort_replace(src, dst):
            raise SystemExit("模拟：替换前进程被杀")
        os.replace = abort_replace

    item = {"name": "旧成片", "output_dir": str(work), "have_upto": 1}
    cfg = {"settings": {"ffmpeg": str(FFMPEG), "ffprobe": str(FFPROBE),
                        "crf": 16, "preset": "medium", "use_nvenc": False}}
    error = ""
    try:
        core.merge_incremental(old_file, [new_file], item, cfg, log=lambda *_: None)
    except BaseException as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    finally:
        core.merge_core = original_merge_core
        os.replace = original_replace
        core._verify_output_file = original_verify
        core._record_verify = original_record

    unique = work / "测试剧1-2_1.mp4"
    return {
        "error": error,
        "existing_exists": existing.exists(),
        "existing_body": read_text(existing)[:16],
        "unique_exists": unique.exists(),
        "unique_body": read_text(unique)[:16],
        "old_exists": old_file.exists(),
        "building": sorted(p.name for p in work.glob(".*building*")),
        "final_exists": existing.exists(),
    }


def test_merge_paths():
    print("\n== A. 合并替换的故障注入 ==")

    r = run_merge_case("merge_fail", "构建失败")
    check("A1 构建失败：原同名成片保留且内容未被改", r["existing_exists"] and r["existing_body"].startswith("EXISTING-MOVIE"), r)
    check("A1 构建失败：旧成片仍在", r["old_exists"], r)
    check("A1 构建失败：building 临时片已清掉", not r["building"], r)
    check("A1 构建失败：确实抛了异常（不是静默成功）", bool(r["error"]), r)

    r = run_merge_case("verify_fail", "自检不通过")
    check("A2 自检失败：原同名成片保留", r["existing_exists"] and r["existing_body"].startswith("EXISTING-MOVIE"), r)
    check("A2 自检失败：building 已清掉", not r["building"], r)

    r = run_merge_case("replace_fail", "替换被占用")
    check("A3 替换失败（播放器占用）：原同名成片保留", r["existing_exists"] and r["existing_body"].startswith("EXISTING-MOVIE"), r)
    check("A3 替换失败：旧成片仍在", r["old_exists"], r)
    check("A3 替换失败：building 已清掉", not r["building"], r)

    r = run_merge_case("abort_before_replace", "替换前被杀")
    check("A4 替换前中断：原同名成片保留", r["existing_exists"] and r["existing_body"].startswith("EXISTING-MOVIE"), r)
    check("A4 替换前中断：旧成片仍在", r["old_exists"], r)

    r = run_merge_case("ok", "正常替换")
    check("A5 正常替换：同名但非受管的文件一个字节都没被动",
          r["existing_exists"] and r["existing_body"].startswith("EXISTING-MOVIE"), r)
    check("A5 正常替换：新成片改写到唯一名 _1（不覆盖别人的文件）",
          r["unique_exists"] and r["unique_body"].startswith("NEW-MERGED-"), r)
    check("A5 正常替换：building 不再残留", not r["building"], r)
    check("A5 正常替换：没有报错", r["error"] == "", r)

    r = run_merge_case("ok_managed", "受管文件原地覆盖", claim_existing=True)
    check("A6 受管文件：同名成片被原地换成新片",
          r["existing_exists"] and r["existing_body"].startswith("NEW-MERGED-"), r)
    check("A6 受管文件：没有多出 _1 副本", not r["unique_exists"], r)
    check("A6 受管文件：没有报错", r["error"] == "", r)


# ==========================================================================
# B. 清单写入保护
# ==========================================================================
def reset_config():
    core.CONFIG_FILE = TMP / "watchlist.json"
    core.CONFIG_LOCK = TMP / "watchlist.json.lock"
    core.LOG_DIR = TMP / "logs"
    core.STATE_FILE = TMP / "state.json"
    for p in (core.CONFIG_FILE, core.CONFIG_LOCK):
        with __import__("contextlib").suppress(OSError):
            p.unlink()


def disk_cfg() -> dict:
    try:
        return json.loads(core.CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def test_config_guard():
    print("\n== B. 清单写入保护 ==")
    reset_config()

    cfg1 = {"settings": {"daily_time": "09:00"}, "items": [{"id": "x1", "name": "A"}]}
    core.save_config(cfg1)
    disk = disk_cfg()
    check("B1 首次写入落盘且 rev=1", disk.get("rev") == 1 and len(disk.get("items") or []) == 1, disk.get("rev"))

    # 模拟界面用旧快照写回（后台已加了一条 x2、rev 已前进）
    cfg2 = {"settings": {"daily_time": "09:00"}, "items": [{"id": "x1", "name": "A"}]}
    cfg2["_rev"] = 1
    core.save_config(cfg2)
    stale_rev = disk_cfg().get("rev")
    cfg2b = {"settings": {"daily_time": "09:00"},
             "items": [{"id": "x1", "name": "A"}, {"id": "x3", "name": "C"}]}
    cfg2b["_rev"] = 1  # 旧快照：不知道 x2 存在
    core.save_config(cfg2b)
    disk = disk_cfg()
    ids = [i["id"] for i in disk["items"]]
    check("B2 版本过期时按 id 并集写回，未丢别人新增的条目",
          set(ids) == {"x1", "x3"} and disk["rev"] > stale_rev, f"ids={ids} rev={disk['rev']}")

    # 先造出 x2 再重跑一次同样的场景，确认 x2 会被保住
    disk["items"].append({"id": "x2", "name": "B"})
    core.CONFIG_FILE.write_text(json.dumps(disk, ensure_ascii=False), encoding="utf-8")
    cfg3 = {"settings": {"daily_time": "09:00"},
            "items": [{"id": "x1", "name": "A"}, {"id": "x3", "name": "C"}]}
    cfg3["_rev"] = 1
    core.save_config(cfg3)
    ids = [i["id"] for i in disk_cfg()["items"]]
    check("B3 旧快照写回后，磁盘独有的 x2 仍在", set(ids) == {"x1", "x2", "x3"}, ids)

    # 精确删除
    ok = core.delete_item("x2", cfg3)
    ids = [i["id"] for i in disk_cfg()["items"]]
    check("B4 delete_item 只删指定条目，其余不动", ok and set(ids) == {"x1", "x3"}, ids)
    check("B4 内存里的那份也同步删掉了", "x2" not in [i["id"] for i in cfg3["items"]], cfg3["items"])

    # 锁互斥：持锁期间第二个拿锁的必须超时
    holder = core.config_lock()
    holder.__enter__()
    busy = ""
    try:
        with core.config_lock(timeout=0.3):
            busy = "拿到了，不该发生"
    except core.ConfigBusy as exc:
        busy = "ConfigBusy"
    finally:
        holder.__exit__(None, None, None)
    check("B5 锁互斥：持锁时第二个进程拿不到锁", busy == "ConfigBusy", busy)

    # 锁被占时 save_config 降级写入，不崩，并留下警告
    import functools
    reset_config()
    cfg4 = {"settings": {}, "items": [{"id": "y1", "name": "Y"}]}
    core.save_config(cfg4)
    original_lock = core.config_lock
    holder2 = original_lock()
    holder2.__enter__()
    core.config_lock = functools.partial(original_lock, timeout=0.3)
    crashed = ""
    try:
        cfg4["items"].append({"id": "y2", "name": "Y2"})
        core.save_config(cfg4)
    except Exception as exc:  # noqa: BLE001
        crashed = f"{type(exc).__name__}: {exc}"
    finally:
        core.config_lock = original_lock
        holder2.__exit__(None, None, None)
    warn = read_text(core.LOG_DIR / "config-warnings.log")
    check("B6 拿不到锁时降级写入而不崩", crashed == "" and len(disk_cfg().get("items") or []) == 2, crashed)
    check("B6 降级情况写进了 config-warnings.log", "拿不到锁" in warn, warn[:120])

    # 并发压测：两个线程各自写，文件必须始终是合法 JSON
    reset_config()
    core.save_config({"settings": {}, "items": []})
    bad = []
    for round_no in range(30):
        def writer(tag):
            local = {"settings": {}, "items": [{"id": f"{tag}{round_no}", "name": tag}]}
            local["_rev"] = 0
            for _ in range(5):
                core.save_config(local)
        threads = [threading.Thread(target=writer, args=(t,)) for t in ("p", "q")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        try:
            json.loads(core.CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            bad.append(str(exc))
    check("B7 30 轮双线程并发写，落盘始终是合法 JSON", not bad, bad[:2])


def main() -> int:
    print(f"临时目录：{TMP}")
    test_merge_paths()
    test_config_guard()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n共 {len(RESULTS)} 项，失败 {len(failed)} 项")
    if failed:
        for name, _, detail in failed:
            print(f"  FAIL {name} -> {detail}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
