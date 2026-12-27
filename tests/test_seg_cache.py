"""断点续传（HLS 分片缓存）的安全条件测试，全程离线。

跑法：
    python tests\test_seg_cache.py

验证四件事：
1. 没下完时，已下好的分片和 manifest 留在 segs 里（下次能接着补）；
2. 同一身份再跑，只补缺的分片，不重下已有的；
3. 换了片源（身份不一致）必须清空重下，不能拿别的源的分片拼；
4. 垃圾回收只清过期的整集缓存，正在写的不会被动。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import updater_core as core  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_seg_"))
core.TMP_DIR = TMP / ".work"
core.TMP_DIR.mkdir(parents=True, exist_ok=True)
core.LOG_DIR = TMP / "logs"

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail="") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


SEG_COUNT = 6
CALLS: list[str] = []
FAIL_AFTER = 99  # 只允许索引小于这个值的分片下载成功


class FakeSeg:
    def __init__(self, i):
        self.url = f"https://cdn.example.com/seg/{i}.ts"
        self.duration = 10.0
        self.key = None
        self.seq = i


class FakePlaylist:
    def __init__(self, count):
        self.is_master = False
        self.variants: list = []
        self.map_uri = None
        self.segments = [FakeSeg(i) for i in range(count)]


def install_fakes() -> None:
    fake_net = types.ModuleType("juhe.net")
    fake_net.parse_playlist = lambda text, url: FakePlaylist(SEG_COUNT)
    fake_net.pick_variant = lambda variants, quality: None
    sys.modules["juhe.net"] = fake_net

    def fake_text(url, headers):
        return "#EXTM3U"

    def fake_bytes(url, headers):
        CALLS.append(url)
        idx = int(url.rsplit("/", 1)[-1].split(".")[0])
        if idx >= FAIL_AFTER:
            raise RuntimeError("模拟：网络中断")
        return b"DATA" * 300 + bytes([idx])

    core._http_text = fake_text
    core._http_bytes = fake_bytes
    # 走到封装这一步就停：本轮只测分片缓存，不真的跑 ffmpeg
    core.ffmpeg_paths = lambda cfg: ("", "")


def run_once(source: str, log_lines: list) -> str:
    spec = SimpleNamespace(kind="hls", url="https://cdn.example.com/master.m3u8", headers={})
    cfg = {"settings": {}}
    dest = TMP / "out" / f"{source}-3.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        core.hls_download_to(
            spec, dest, cfg, log_lines.append, None, 4,
            cache_key="测试剧-3",
            cache_identity={"provider": "juhe", "source": source, "episode": 3},
        )
        return ""
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


def seg_dirs() -> list[Path]:
    root = core.TMP_DIR / core.SEG_CACHE_DIR
    return sorted(p for p in root.glob("*") if p.is_dir()) if root.exists() else []


def main() -> int:
    install_fakes()
    print(f"临时目录：{TMP}")

    # --- 第一次：第 4 个分片起全部失败，应保留前 4 个分片 ---
    global FAIL_AFTER, CALLS
    FAIL_AFTER = 4
    CALLS = []
    logs: list[str] = []
    err = run_once("yeguo", logs)
    dirs = seg_dirs()
    check("1 分片没下全会抛错，不静默成功", "分片下载失败" in err, err)
    check("1 已完成的 4 个分片留在 segs 里", len(dirs) == 1 and
          len(list(dirs[0].glob("*.ts"))) == 4 if dirs else False,
          [p.name for p in dirs])
    manifest = {}
    if dirs:
        manifest = json.loads((dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    check("1 manifest 记了身份（片源/集/分片数）",
          manifest.get("identity") == {"provider": "juhe", "source": "yeguo",
                                       "episode": 3, "segments": SEG_COUNT,
                                       "key": "测试剧-3"}, manifest.get("identity"))
    check("1 manifest 记了每个分片的真实大小", len(manifest.get("sizes") or {}) == 4,
          list((manifest.get("sizes") or {}).keys()))

    # --- 第二次：网络恢复，同身份，应该只补缺的 2 个 ---
    FAIL_AFTER = 99
    CALLS = []
    logs = []
    err = run_once("yeguo", logs)
    check("2 同身份只补缺分片（请求数=2，不是 6）", len(CALLS) == 2, CALLS)
    check("2 日志里写明在续传", any("断点续传" in x for x in logs), logs[:3])
    check("2 分片齐了以后才走到 ffmpeg（本测试故意让它停在那里）",
          "ffmpeg" in err.lower() or "封装" in err, err)
    check("2 失败/中止后缓存继续留着（不删已下好的）", len(seg_dirs()) == 1, seg_dirs())

    # --- 第三次：换片源，身份对不上，必须清空重下 ---
    FAIL_AFTER = 99
    CALLS = []
    logs = []
    err = run_once("youzi", logs)
    check("3 换源后提示身份不一致并清空", any("身份" in x for x in logs), logs[:4])
    check("3 换源后重新下了全部分片（请求数=6）", len(CALLS) == SEG_COUNT, CALLS)
    check("3 现在只剩新身份的缓存目录", len(seg_dirs()) == 1,
          [p.name for p in seg_dirs()])

    # --- 第四次：GC 只清过期的，不动新鲜的 ---
    stale = seg_dirs()
    old = time.time() - 5 * 3600
    for p in stale:
        for f in p.glob("*"):
            os.utime(f, (old, old))
        os.utime(p, (old, old))
    fresh_dir = core.TMP_DIR / core.SEG_CACHE_DIR / "正在下载-9-deadbeef"
    fresh_dir.mkdir(parents=True)
    (fresh_dir / "00000.ts").write_bytes(b"x" * 1024)
    result = core.gc_work_dir({"settings": {"gc_keep_hours": 2}}, lambda *_: None)
    left = [p.name for p in seg_dirs()]
    check("4 GC 清掉了过期的那一集缓存", stale and stale[0].name not in left, left)
    check("4 GC 没动正在写的那一集", fresh_dir.name in left, left)
    check("4 GC 报出了清理数量", result.get("removed", 0) >= 1, result)

    # --- 第五次：目录为空时 GC 顺手把 segs 本身也收掉 ---
    for p in seg_dirs():
        shutil.rmtree(p, ignore_errors=True)
    old2 = time.time() - 5 * 3600
    os.utime(core.TMP_DIR / core.SEG_CACHE_DIR, (old2, old2))
    core.gc_work_dir({"settings": {"gc_keep_hours": 2}}, lambda *_: None)
    check("5 segs 空了以后目录本身也被收掉",
          not (core.TMP_DIR / core.SEG_CACHE_DIR).exists(),
          (core.TMP_DIR / core.SEG_CACHE_DIR).exists())

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n共 {len(RESULTS)} 项，失败 {len(failed)} 项")
    for name, _, detail in failed:
        print(f"  FAIL {name} -> {detail}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
