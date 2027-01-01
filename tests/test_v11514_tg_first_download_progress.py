# -*- coding: utf-8 -*-
"""v1.15.14 · Telegram 首次追更即下载 + 下载过程有进度

用户报的两个体验缺陷：
1) 首次添加条目后，第一次点「开始追更」一个文件都不下，要再点一次才开始；
2) Telegram 下载期间界面进度条不动（tdl 阻塞在 run_tdl 里，进度只在收尾时跳一下）。

这里钉住：
- 首次（无 last_message_id、have_upto=0）就走下载，不再只记基线；
- 下载过程中进度真的往前走（暂存目录长了多少 → 进度条走多少），且日志留痕；
- 轮询执行器（run_tdl_polled）在真实线程下能多次回报、异常原样回抛。
"""
import json
import shutil
import subprocess
import sys
import tempfile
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


def rec(ep, mid, size=5 * 1024 * 1024, dur=600, chat="t.me/a", chat_id=-1001):
    return {"id": int(mid), "file": f"ep{ep}.mp4", "ep": int(ep), "exact": True,
            "dur": int(dur), "size": int(size), "chat": chat, "chat_id": chat_id}


work = Path(tempfile.mkdtemp(prefix="omiyra-v11514-"))
mat = work / "material"
mat.mkdir(parents=True)
cfg = core.default_config()
# v1.15.15 起 run_item 会在「本侧没新集」时去认对面（影库↔Telegram），本文件只测
# 首次追更与下载进度，与认对面无关，这里掐掉以免真的上网搜剧。
core.discover_side = lambda *a, **k: False

# ---------------------------------------------------------------- 1) 首次即下载
logs: list[str] = []
download_calls: list[list[int]] = []


def fake_check(item, cfg_, log=None, progress=None):
    res = core.CheckResult(latest=2, note="频道里「双生」到第 2 集，本地第 0 集，待补 2 集",
                           new_messages=[rec(1, 101), rec(2, 102)],
                           title=item.get("name") or "")
    res.latest_msg = 900
    return res


def fake_download(item, targets, cfg_, log, progress=None):
    download_calls.append([int(m.get("ep") or 0) for m in targets])
    out = []
    for m in targets:
        p = mat / f"{core.safe_name(item['name'])}-{int(m['ep'])}.mp4"
        p.write_bytes(b"\0" * 2048)
        out.append(p)
    return out


real_check_cached = core._tg_check_cached
real_download = core.download_telegram
real_stale = core._sources_stale
core._tg_check_cached = fake_check
core.download_telegram = fake_download
core._sources_stale = lambda item: False
try:
    item = {"id": "first", "name": "双生", "kind": "telegram", "telegram_chat": "",
            "telegram_chats": [{"chat": "t.me/a", "chat_id": -1001}],
            "have_upto": 0, "auto_merge": False, "material_dir": str(mat)}
    state = {"items": {}}
    res = core.run_item(item, cfg, state, logs.append)
finally:
    core._tg_check_cached = real_check_cached
    core.download_telegram = real_download
    core._sources_stale = real_stale

check(len(download_calls) == 1,
      f"首次追更应该直接开始下载，实际下载调用 {len(download_calls)} 次")
check(download_calls and download_calls[0] == [1, 2],
      f"首次应补第 1、2 集，实际 {download_calls}")
check(res.get("status") == "ok", f"首次追更不该判失败，实际 {res.get('status')} / {res.get('message')}")
check("已下载" in str(res.get("message") or ""), f"结果要说明已下载，实际 {res.get('message')}")
check(int(item.get("last_message_id") or 0) == 102,
      f"首次跑完要把基线（这批最新消息 ID）记上，实际 {item.get('last_message_id')}")
check(any("首次追更" in line for line in logs),
      f"日志要写明这是首次追更，实际 {[l for l in logs if '首次' in l][:3]}")
check(int(res.get("have") or 0) == 0, "首次追更不改本地集数（没合并就还是 0）")

# 对照组：频道里没有更新的集，仍然不该下载（不能因为去掉基线就变成每次乱下）
download_calls.clear()


def fake_check_none(item, cfg_, log=None, progress=None):
    res = core.CheckResult(latest=2, note="频道里「双生」到第 2 集，本地第 2 集，已是最新",
                           new_messages=[], title=item.get("name") or "")
    res.latest_msg = 900
    return res


core._tg_check_cached = fake_check_none
core.download_telegram = fake_download
core._sources_stale = lambda item: False
try:
    item2 = dict(item, id="up-to-date", have_upto=2, last_message_id=880)
    res2 = core.run_item(item2, cfg, {"items": {}}, logs.append)
finally:
    core._tg_check_cached = real_check_cached
    core.download_telegram = real_download
    core._sources_stale = real_stale

check(not download_calls, "已是最新时不该调下载")
check("已是最新" in str(res2.get("message") or ""), f"实际 {res2.get('message')}")

# ---------------------------------------------------------------- 2) 下载过程有进度
title = "双生"
targets = [rec(1, 501), rec(2, 502)]
progs: list[tuple[float, str]] = []

real_polled = core.run_tdl_polled
real_dur = core._tg_duration


def fake_polled(args, cfg_, timeout, on_tick=None, interval=0.8):
    d = Path(args[args.index("-d") + 1])
    payload = json.loads(Path(args[args.index("-f") + 1]).read_text(encoding="utf-8"))
    for m in payload["messages"]:
        p = d / f"{title}-{m['id']}_{Path(m.get('file') or 'v.mp4').name}"
        p.write_bytes(b"\0" * (5 * 1024 * 1024))
        if on_tick:
            on_tick()
    return subprocess.CompletedProcess(args, 0, "", "")


core.run_tdl_polled = fake_polled
core._tg_duration = lambda path, cfg_: 600.0
prog_logs: list[str] = []
try:
    got = core.download_telegram(dict(item, id="prog"), [dict(t) for t in targets],
                                 cfg, prog_logs.append,
                                 lambda frac, text: progs.append((round(float(frac), 4), str(text))))
finally:
    core.run_tdl_polled = real_polled
    core._tg_duration = real_dur

check(len(got) == 2, f"两集都该落到素材目录，实际 {len(got)}")
check(len(progs) >= 4, f"下载过程要多次回报进度，实际只有 {len(progs)} 次：{progs}")
check(all(b[0] >= a[0] for a, b in zip(progs, progs[1:])) if len(progs) > 1 else False,
      f"进度不能倒退，实际 {progs}")
mid = [p for p in progs if "下载中" in p[1]]
check(len(mid) >= 1, f"下载过程中要有「下载中 … 已下多少」这种回报，实际 {progs}")
check(any("个文件" in p[1] for p in mid), f"文字里要带文件个数，实际 {mid}")
span = progs[-1][0] - progs[0][0]
check(span >= 0.3, f"进度条要真的往前走（≥0.3），实际只走了 {span:.2f}：{progs}")
check(progs[-1][1] == "下载完成", f"收尾应报「下载完成」，实际 {progs[-1][1]}")
check(any("下载中" in line for line in prog_logs),
      "日志里要留下下载中记录（没有 progress.json 时界面靠日志兜底）")

# ---------------------------------------------------------------- 3) 轮询执行器
ticks = [0]


def slow_run_tdl(args, cfg_, timeout=180):
    d = Path(args[args.index("-d") + 1]) if "-d" in args else None
    for _ in range(3):
        time.sleep(0.15)
        if d is not None:
            (d / "x.bin").write_bytes(b"\0" * 1024)
    return subprocess.CompletedProcess(args, 0, "ok", "")


real_run_tdl = core.run_tdl
core.run_tdl = slow_run_tdl
try:
    proc = core.run_tdl_polled(["download", "-d", str(work)], cfg, timeout=10,
                               on_tick=lambda: ticks.__setitem__(0, ticks[0] + 1),
                               interval=0.1)
finally:
    core.run_tdl = real_run_tdl

check(proc.returncode == 0, "轮询执行器要把 returncode 原样交回")
check(ticks[0] >= 2, f"阻塞命令跑的过程中要多次回调，实际 {ticks[0]} 次")


def boom_run_tdl(args, cfg_, timeout=180):
    raise subprocess.TimeoutExpired(args, timeout)


core.run_tdl = boom_run_tdl
raised = ""
try:
    core.run_tdl_polled(["download"], cfg, timeout=1, interval=0.05)
except subprocess.TimeoutExpired:
    raised = "timeout"
finally:
    core.run_tdl = real_run_tdl
check(raised == "timeout", "超时要原样抛给调用方（不能被线程吞掉）")

# ---------------------------------------------------------------- 4) 目录用量
empty = work / "empty"
empty.mkdir()
check(core.dir_usage(empty) == (0, 0), "空目录应为 0 字节 0 个文件")
(empty / "a.bin").write_bytes(b"\0" * 100)
(empty / "b.bin").write_bytes(b"\0" * 50)
b, n = core.dir_usage(empty)
check((b, n) == (150, 2), f"目录用量应为 150 字节 2 个文件，实际 {b}/{n}")

shutil.rmtree(work, ignore_errors=True)

print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_v11514_tg_first_download_progress: 全部通过")
