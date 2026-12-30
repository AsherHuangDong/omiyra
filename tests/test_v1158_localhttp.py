# -*- coding: utf-8 -*-
"""v1.15.8：本机 HTTP 片源（`localhttp`）的边界与落盘口径。

这条源是第十轮端到端取证的底座：它只认回环地址、只认 `index.json` 这一种目录格式、
落盘命名要和真实源一致（`剧名-集数.mp4`）。一旦它悄悄放宽了边界（比如允许外网地址、
或把没下全的 300 KB 当成功），端到端就会变成"假片源假通过"，比不测更糟。

本测试不起 GUI、不碰库，只在本地 127.0.0.1 上起一个只读小服务：
- 目录解析：正常 3 集 / 空目录 / 集地址指向内网都各自有明确结论；
- 外网地址、缺地址一律拒绝，不进网络；
- 直链 mp4：落盘、命名、过 1 MB 闸；不足 1 MB 必须失败且不留 `.part`；
- 明文 HLS：分片拼 + 流复制成 mp4，产物能被 ffprobe 读出时长；
- 加密 HLS：明确报"不支持"，不硬解。
"""
import http.server
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core          # noqa: E402
from engine import localhttp         # noqa: E402

ok = 0
bad: list[str] = []


def check(cond: bool, msg: str) -> None:
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


FFMPEG = next((p for p in (
    r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe",
    shutil.which("ffmpeg") or "",
) if p and Path(p).exists()), "")
FFPROBE = next((p for p in (
    r"D:\ffmpeg-8.0.1-full_build\bin\ffprobe.exe",
    shutil.which("ffprobe") or "",
) if p and Path(p).exists()), "")

ROUTES: dict[str, tuple[bytes, str]] = {}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):                                   # noqa: N802
        item = ROUTES.get(urlsplit(self.path).path)
        if item is None:
            self.send_error(404, "not found")
            return
        body, ctype = item
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):                        # noqa: A003
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
BASE = f"http://127.0.0.1:{PORT}"
threading.Thread(target=server.serve_forever, daemon=True).start()
TMP = Path(tempfile.mkdtemp(prefix="localhttp-test-"))
quiet = lambda *a, **k: None                       # noqa: E731


def put(path: str, body, ctype: str) -> None:
    ROUTES[path] = (body if isinstance(body, bytes) else body.encode("utf-8"), ctype)


try:
    # ---------- 1) 回环判定 ----------
    for good in ("http://127.0.0.1:1/a.json", "http://localhost:8080/x",
                 "http://[::1]:9000/y.mp4"):
        check(localhttp.is_loopback(good), f"{good} 应算回环地址")
    for evil in ("http://192.168.1.9/a.json", "https://example.com/x.mp4",
                 "http://127.0.0.1.evil.com/a.json", ""):
        check(not localhttp.is_loopback(evil), f"{evil!r} 不该算回环地址")

    # ---------- 2) 目录解析 ----------
    put("/ok/index.json", json.dumps({
        "title": "边界剧", "season": "第一季",
        "episodes": [
            {"no": 3, "name": "第3集", "duration": 3, "url": f"{BASE}/media/ep3.mp4"},
            {"no": 1, "name": "第1集", "duration": 3, "url": f"{BASE}/media/ep1.mp4"},
            {"no": 2, "name": "第2集", "duration": 3, "url": f"{BASE}/media/ep2.mp4"},
            {"no": 0, "url": ""},                       # 脏数据：应被跳过
        ],
    }), "application/json")
    put("/empty/index.json", json.dumps({"title": "空剧", "episodes": []}),
        "application/json")
    put("/evil/index.json", json.dumps({
        "title": "内网剧",
        "episodes": [{"no": 1, "url": "http://10.0.0.5/ep1.mp4"}],
    }), "application/json")

    res = localhttp.check({"id": "t1", "kind": "localhttp", "name": "边界剧",
                           "url": f"{BASE}/ok/index.json"}, {}, quiet)
    check(not res.error, f"正常目录不该报错，实际 {res.error!r}")
    check(res.latest == 3, f"最新集应取最大集号 3，实际 {res.latest}")
    check([e.index for e in res.episodes] == [1, 2, 3],
          f"集号要按序排好并且丢掉脏行，实际 {[e.index for e in res.episodes]}")
    check(res.source_id == "localhttp", f"source_id 应为 localhttp，实际 {res.source_id!r}")
    check("共 3 集" in (res.note or ""), f"说明里要报集数，实际 {res.note!r}")

    res = localhttp.check({"id": "t2", "kind": "localhttp", "name": "空剧",
                           "url": f"{BASE}/empty/index.json"}, {}, quiet)
    check(bool(res.error) and "一集都没" in (res.error or ""),
          f"空目录要明确报没解析出集，实际 {res.error!r}")

    res = localhttp.check({"id": "t3", "kind": "localhttp", "name": "内网剧",
                           "url": f"{BASE}/evil/index.json"}, {}, quiet)
    check(bool(res.error) and "拒绝下载" in (res.error or ""),
          f"集地址指向内网要拒绝，实际 {res.error!r}")

    res = localhttp.check({"id": "t4", "kind": "localhttp", "name": "外网剧",
                           "url": "https://example.com/index.json"}, {}, quiet)
    check(bool(res.error) and "回环" in (res.error or ""),
          f"外网目录地址要拒绝，实际 {res.error!r}")

    res = localhttp.check({"id": "t5", "kind": "localhttp", "name": "没地址"}, {}, quiet)
    check(bool(res.error) and "没填目录地址" in (res.error or ""),
          f"缺地址要明确报错，实际 {res.error!r}")

    # ---------- 3) 直链 mp4 落盘 ----------
    big = bytes(1_200_000)
    put("/media/ep1.mp4", big, "video/mp4")
    put("/small/ep1.mp4", bytes(300_000), "video/mp4")
    material = TMP / "素材"
    cfg = {"settings": {"ffmpeg": FFMPEG, "ffprobe": FFPROBE}, "items": []}
    item = {"id": "t1", "kind": "localhttp", "name": "边界 剧",
            "url": f"{BASE}/ok/index.json", "material_dir": str(material)}
    got = localhttp.download(item, [core.EpisodeRef(index=1, name="第1集",
                                                   url=f"{BASE}/media/ep1.mp4")],
                             cfg, quiet)
    target = material / "边界 剧-1.mp4"
    check(len(got) == 1 and got[0] == target, f"应落成 `剧名-1.mp4`，实际 {got}")
    check(target.exists() and target.stat().st_size == len(big),
          "落盘大小要与源一致")
    check(not (material / (target.name + ".part")).exists(), "成功后不该留 .part")

    # 已存在且够大：直接复用，不重下
    again = localhttp.download(item, [core.EpisodeRef(index=1, name="第1集",
                                                      url=f"{BASE}/small/ep1.mp4")],
                               cfg, quiet)
    check(again and again[0] == target and target.stat().st_size == len(big),
          "素材已齐时不该拿小文件覆盖")

    # 不足 1 MB：必须失败、不留半截
    try:
        localhttp.download(dict(item, name="小文件剧"),
                           [core.EpisodeRef(index=1, name="第1集",
                                            url=f"{BASE}/small/ep1.mp4")], cfg, quiet)
        check(False, "300 KB 的素材应当失败")
    except RuntimeError as exc:
        check("过小" in str(exc), f"失败说明要点出过小，实际 {exc}")
        check(not (material / "小文件剧-1.mp4").exists(), "失败的集不该留成品")
        check(not (material / "小文件剧-1.mp4.part").exists(), "失败的集不该留 .part")

    # ---------- 4) 明文 HLS ----------
    if not FFMPEG:
        print("[跳过] 本机没有 ffmpeg，明文/加密 HLS 两组不跑")
    else:
        ts = TMP / "seg1.ts"
        # 夹具要自己就过 1 MB 闸：用带噪点的 testsrc2 + 低 CRF，别指望 -b:v 撑体积
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                        "-i", "testsrc2=size=640x360:rate=25:duration=4",
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
                        "-f", "mpegts", str(ts)], check=True, timeout=180)
        seg = ts.read_bytes()
        check(len(seg) >= localhttp.MEDIA_MIN_BYTES,
              f"夹具分片要过 1 MB 闸（实际 {len(seg)} 字节）")
        put("/hls/seg1.ts", seg, "video/mp2t")
        put("/hls/index.m3u8",
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n"
            "#EXTINF:4.0,\nseg1.ts\n#EXT-X-ENDLIST\n",
            "application/vnd.apple.mpegurl")
        hls_material = TMP / "素材hls"
        hls_item = {"id": "t6", "kind": "localhttp", "name": "HLS 剧",
                    "url": f"{BASE}/hls/index.m3u8", "material_dir": str(hls_material)}
        out = localhttp.download(hls_item, [core.EpisodeRef(index=2, name="第2集",
                                                           url=f"{BASE}/hls/index.m3u8")],
                                 cfg, quiet)
        dest = hls_material / "HLS 剧-2.mp4"
        check(out and out[0] == dest and dest.exists(), f"HLS 应转出 mp4，实际 {out}")
        check(dest.exists() and dest.stat().st_size >= localhttp.MEDIA_MIN_BYTES,
              "HLS 产物要过 1 MB 闸")
        check(not any(hls_material.glob("*.part")), "HLS 转完不该留 .part / .ts.part")
        probe = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                                "format=duration", "-of",
                                "default=nw=1:nk=1", str(dest)],
                               capture_output=True, text=True, timeout=120)
        dur = 0.0
        try:
            dur = float((probe.stdout or "0").strip().splitlines()[0])
        except (ValueError, IndexError):
            dur = 0.0
        check(abs(dur - 4.0) < 1.2, f"HLS 产物时长应约 4 秒，实际 {dur}")

        # 加密 HLS：明确不支持，不硬解、不落成品
        put("/enc/index.m3u8",
            "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"k.bin\"\n"
            "#EXTINF:4.0,\nseg1.ts\n#EXT-X-ENDLIST\n",
            "application/vnd.apple.mpegurl")
        enc_material = TMP / "素材enc"
        enc_item = dict(hls_item, name="加密剧", material_dir=str(enc_material))
        try:
            localhttp.download(enc_item, [core.EpisodeRef(index=1, name="第1集",
                                                          url=f"{BASE}/enc/index.m3u8")],
                               cfg, quiet)
            check(False, "加密 HLS 应当明确失败")
        except RuntimeError as exc:
            check("加密" in str(exc), f"失败说明要点出加密，实际 {exc}")
            check(not (enc_material / "加密剧-1.mp4").exists(), "加密集不该留成品")
            check(not any(enc_material.glob("*.part")), "加密集不该留 .part")
finally:
    server.shutdown()
    server.server_close()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_v1158_localhttp: 全部通过")
