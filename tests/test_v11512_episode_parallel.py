# -*- coding: utf-8 -*-
"""v1.15.12 · 一集一集地下 → 多集同时下

用户实机看到的现象："还是一集一集的下载，并没有并行下载"。
根因：三条站点下载链路（柚子 / 通用片源 / 本机 HTTP）都是 `for ep in targets`
串行，一集内部虽然开了 8 个分片线程，但**集与集之间从不同时进行**；Telegram
也没给 tdl 传 `-l`，tdl 自己默认只并发 2 个文件。

这轮验的是"同时下几集"这件事本身：
1. 设置项语义（单剧下载并发 / 每集分片并发 / 频道下载并发）
2. 并行度是真的（实测同时在跑的集数 ≥ 2，墙上时间显著短于串行）
3. 一集失败不连坐（其余集继续跑完，已下文件留在磁盘）
4. 进度单调（并行也不能往回跳）
5. 本机 HTTP 片源走同一条并行通道（e2e 因此覆盖真实链路）
6. tdl 真的带上 `-l N`
"""
import http.server
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import updater_core as core  # noqa: E402

ok = 0
bad: list[str] = []


def check(cond, msg):
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


def quiet(_msg=""):
    pass


def cfg_of(parallel=3, jobs=8, tg_tasks=4):
    return {"settings": {"episode_parallel": parallel, "episode_jobs": jobs,
                         "telegram_download_tasks": tg_tasks,
                         "material_dir": tempfile.gettempdir()}}


# ---------------------------------------------------------------- 1) 设置项语义
base = core.default_config()["settings"]
check(base.get("episode_parallel") == 3,
      f"默认应同时下 3 集，实际 {base.get('episode_parallel')}")
check(base.get("episode_jobs") == 8, f"每集分片并发默认仍是 8，实际 {base.get('episode_jobs')}")
check(base.get("telegram_download_tasks") == 4,
      f"tdl 默认同时下 4 个文件，实际 {base.get('telegram_download_tasks')}")
check(core.episode_parallel(cfg_of(parallel=0)) == 3, "写成 0 应按默认 3 处理")
check(core.episode_parallel(cfg_of(parallel=99)) == core.EPISODE_PARALLEL_MAX,
      f"超出上限要夹到 {core.EPISODE_PARALLEL_MAX}")
check(core.episode_parallel(cfg_of(parallel=1)) == 1, "写 1 = 退回串行")
check(core.segment_jobs(cfg_of(jobs=8), 1) == 8, "串行时每集分片仍是 8 路")
check(core.segment_jobs(cfg_of(jobs=8), 3) == 2,
      f"3 集并行时每集分片应均分到 2 路，实际 {core.segment_jobs(cfg_of(jobs=8), 3)}")
check(core.segment_jobs(cfg_of(jobs=8), 8) == 2, "8 集并行时每集至少保 2 路，不降到 1")

gui_src = (ROOT / "gui.py").read_text(encoding="utf-8")
check('"episode_parallel": ("单剧下载并发"' in gui_src,
      "设置页「单剧下载并发」应绑到 episode_parallel")
check('"episode_jobs": ("每集分片并发"' in gui_src,
      "设置页要把老设置项如实写成「每集分片并发」")
check('"telegram_download_tasks": ("频道下载并发"' in gui_src,
      "设置页要能改 tdl 的并发文件数")

work = Path(tempfile.mkdtemp(prefix="omiyra-par-"))


def eps(n):
    return [core.EpisodeRef(index=i, name=f"第{i}集", url=f"http://127.0.0.1/x/{i}.mp4",
                            duration=10) for i in range(1, n + 1)]


# ------------------------------------------------- 2) 并行度是真的：数峰值并发
def run_with_probe(parallel, n=4, delay=0.30):
    """用假 worker（每集 sleep）量：同时在跑的集数峰值 + 墙上时间。"""
    live = [0]
    peak = [0]
    lock = threading.Lock()

    def worker(ep, tick):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        try:
            tick(0.1, "开始")
            time.sleep(delay)
            p = work / f"probe-{ep.index}.mp4"
            p.write_bytes(b"x")
            tick(1.0, "完成")
            return p
        finally:
            with lock:
                live[0] -= 1

    t0 = time.time()
    out = core._download_episodes({"id": "probe"}, eps(n), cfg_of(parallel=parallel),
                                  quiet, None, worker, label="下载")
    return out, time.time() - t0, peak[0]


serial_out, serial_sec = None, None
out1, serial_sec, peak1 = run_with_probe(1)
out3, par_sec, peak3 = run_with_probe(3)
out4, par4_sec, peak4 = run_with_probe(4)
check(len(out1) == 4 and len(out3) == 4 and len(out4) == 4, "每条都要回 4 个路径")
check(peak1 == 1, f"并行度 1 时峰值并发应恰好 1，实际 {peak1}")
check(peak3 == 3, f"并行度 3 时应真有 3 集同时在跑，实际 {peak3}")
check(peak4 == 4, f"并行度 4 时应真有 4 集同时在跑，实际 {peak4}")
check(par_sec < serial_sec * 0.6,
      f"3 路并行的墙上时间应明显短于串行（串行 {serial_sec:.2f}s / 并行 {par_sec:.2f}s）")
check(par4_sec < serial_sec * 0.5,
      f"4 路并行应再快一档（串行 {serial_sec:.2f}s / 并行 {par4_sec:.2f}s）")

# ------------------------------------------------- 3) 一集失败不连坐 + 顺序
def worker_fail(ep, tick):
    if int(ep.index) == 3:
        raise RuntimeError("模拟第 3 集站点 500")
    p = work / f"keep-{ep.index}.mp4"
    p.write_bytes(b"y")
    tick(1.0, "完成")
    return p


err = None
try:
    core._download_episodes({"id": "fail"}, eps(4), cfg_of(parallel=3), quiet, None,
                            worker_fail, label="下载")
except Exception as exc:  # noqa: BLE001
    err = exc
check(err is not None and "第 3 集" in str(err), f"应把第 3 集的错误抛出来，实际 {err}")
for i in (1, 2, 4):
    check((work / f"keep-{i}.mp4").exists(),
          f"第 {i} 集不该被第 3 集的失败连坐，落盘文件应还在")

order = [p.name for p in out4]
check(order == ["probe-1.mp4", "probe-2.mp4", "probe-3.mp4", "probe-4.mp4"],
      f"返回路径要按集数排序（并行完成顺序是乱的），实际 {order}")

print(f"并行度取证（每集 0.30s，4 集）：串行峰值 {peak1} / 1 路 {serial_sec:.2f}s；"
      f"3 路峰值 {peak3} / {par_sec:.2f}s；4 路峰值 {peak4} / {par4_sec:.2f}s")
print(f"  提速：3 路 ×{serial_sec / par_sec:.2f}，4 路 ×{serial_sec / par4_sec:.2f}")

# ------------------------------------------------- 4) 进度单调
seen: list[float] = []


def worker_prog(ep, tick):
    for frac in (0.2, 0.5, 0.9):
        tick(frac, f"第 {ep.index} 集 {int(frac * 100)}%")
        time.sleep(0.02)
    return work / f"prog-{ep.index}.mp4"


for p in work.glob("prog-*.mp4"):
    p.unlink()
core._download_episodes({"id": "prog"}, eps(4), cfg_of(parallel=4), quiet,
                        lambda v, _t: seen.append(v), worker_prog, label="下载")
check(seen == sorted(seen), f"并行时进度也不能往回跳，实际 {seen[:8]}…")
check(seen and seen[-1] >= 0.95, f"跑完进度应到顶（≤0.999 收口），实际 {seen[-1] if seen else None}")

# -------------------------------------- 5) 本机 HTTP 片源：真字节、真并行
SIZE = 1_400_000


class SlowMp4(http.server.BaseHTTPRequestHandler):
    """每集 1.4 MB，分 20 段慢慢吐（约 0.5 s）——串行 4 集 ≈ 2 s，4 路并行 ≈ 0.6 s。"""

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(SIZE))
        self.end_headers()
        block = b"\0" * (SIZE // 20)
        for _ in range(20):
            try:
                self.wfile.write(block)
                self.wfile.flush()
            except OSError:
                return
            time.sleep(0.025)

    def log_message(self, *_a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowMp4)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

real_ffmpeg = core.ffmpeg_paths
core.ffmpeg_paths = lambda cfg: ("ffmpeg", "ffprobe")  # 本夹具是直链 mp4，不转封装
try:
    from engine import localhttp

    def run_local(parallel, tag):
        mat = work / f"local-{parallel}-{tag}"
        mat.mkdir(parents=True, exist_ok=True)
        cfg = {"settings": {"material_dir": str(mat), "episode_parallel": parallel,
                            "episode_jobs": 8, "ffmpeg": "", "ffprobe": ""}}
        item = {"name": "并行测试剧", "material_dir": str(mat)}
        targets = [core.EpisodeRef(index=i, name=f"第{i}集", duration=10,
                                   url=f"http://127.0.0.1:{port}/ep{i}.mp4")
                   for i in range(1, 5)]
        t0 = time.time()
        files = localhttp.download(item, targets, cfg, quiet, None)
        return files, time.time() - t0, mat

    f1, t1, _m1 = run_local(1, "seq")
    f4, t4, _m4 = run_local(4, "par4")
finally:
    core.ffmpeg_paths = real_ffmpeg
    srv.shutdown()

check(len(f1) == 4 and len(f4) == 4, f"本机片源两种并行度都要下满 4 集，实际 {len(f1)}/{len(f4)}")
check(all(p.stat().st_size >= localhttp.MEDIA_MIN_BYTES for p in f4),
      "并行下完的 4 集都要过 1 MB 门槛")
check(t4 < t1 * 0.65,
      f"本机片源 4 路并行应明显快于串行（串行 {t1:.2f}s / 并行 {t4:.2f}s）")
print(f"本机 HTTP 片源取证（4 集 × 1.4 MB，每集慢吐 ~0.5s）：串行 {t1:.2f}s → 4 路 {t4:.2f}s"
      f"（×{t1 / t4:.2f}）")

# ------------------------------------------------- 6) tdl 必须带 -l N
seen_args: list[list[str]] = []
real_run_tdl = core.run_tdl
real_dur = core._tg_duration
mat_tg = work / "tg"
mat_tg.mkdir(parents=True, exist_ok=True)


def fake_run_tdl(args, cfg, timeout=180):
    seen_args.append(list(args))
    d = Path(args[args.index("-d") + 1])
    payload = json.loads(Path(args[args.index("-f") + 1]).read_text(encoding="utf-8"))
    for m in payload["messages"]:
        (d / f"频道剧-{m['id']}_{Path(m.get('file') or 'v.mp4').name}").write_bytes(
            b"\0" * (2 * 1024 * 1024))
    return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()


core.run_tdl = fake_run_tdl
core._tg_duration = lambda path, cfg: 600.0
try:
    item_tg = {"id": "tgpar", "name": "频道剧", "kind": "telegram", "telegram_chat": "",
               "material_dir": str(mat_tg), "have_upto": 0}
    targets_tg = [{"id": 900 + i, "file": f"ep{i}.mp4", "ep": i, "type": "message",
                   "dur": 600, "chat": "", "chat_id": 0} for i in range(1, 7)]
    cfg_tg = cfg_of()
    cfg_tg["settings"]["material_dir"] = str(mat_tg)
    cfg_tg["settings"]["tg_chat_id"] = -1001
    item_tg["tg_chat_id"] = -1001
    core.download_telegram(item_tg, targets_tg, cfg_tg, quiet)
finally:
    core.run_tdl = real_run_tdl
    core._tg_duration = real_dur

check(len(seen_args) == 1, f"一个频道应只跑一次 tdl，实际 {len(seen_args)} 次")
args0 = seen_args[0]
check("-l" in args0, f"tdl 命令行必须带 -l，实际 {args0}")
if "-l" in args0:
    limit = args0[args0.index("-l") + 1]
    check(limit == "4", f"6 集 + 并发设 4 应传 -l 4，实际 {limit}")

shutil.rmtree(work, ignore_errors=True)

print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_v11512_episode_parallel: 全部通过")
