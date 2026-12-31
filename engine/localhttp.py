# -*- coding: utf-8 -*-
"""本机 HTTP 片源（`localhttp`）：端到端回归用的最小片源适配器。

为什么单独做一条源：真实站点会变、会限流、要账号。拿它做「配置 → 发现新集 →
下载 → 合并 → 入库」的端到端验证时，失败原因永远分不清是站点变了还是链路断了。
这条源只认**回环地址**（127.0.0.1 / localhost / ::1），把本地 HTTP 上的 HLS/MP4
夹具当片源，走的却是和真实源**完全相同的**下载、合并、入库、账本代码。

夹具协议（一条源 = 一个 index.json）：

    GET <条目 url> →
    {
      "title": "显示名",
      "season": "第一季",
      "episodes": [
        {"no": 1, "name": "第1集", "duration": 10,
         "url": "http://127.0.0.1:PORT/<剧>/ep1.m3u8"}      # 也可以直接给 .mp4
      ]
    }

本模块只做两件事：`check()` 读目录、`download()` 取素材。合并、校验、入库、
集级账本全部走引擎原路，一行都不绕过。
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
# 与引擎的 MIN_OUTPUT_BYTES_FLOOR 同口径：一集素材小于 1 MB 一律当没下全
MEDIA_MIN_BYTES = 1024 * 1024
SOURCE_ID = "localhttp"


def _host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").strip("[]").lower()
    except ValueError:
        return ""


def is_loopback(url: str) -> bool:
    """只允许本机地址：这条源不该被拿去访问外网。"""
    return _host_of(url) in {h.strip("[]") for h in LOOPBACK_HOSTS}


def _get(url: str, tries: int = 3, timeout=(5, 20)):
    """带小退避的 GET；失败抛 RuntimeError（文案里带状态码，便于排查）。"""
    import requests  # noqa: PLC0415 —— 与引擎其它地方一致：延迟导入

    last: Exception | None = None
    for attempt in range(max(1, int(tries))):
        try:
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt + 1 >= tries:
                break
            time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"HTTP 读取失败：{str(last)[:120]}")


def check(item: dict, cfg: dict, log=print):
    """读 index.json，把集数交给引擎（返回 core.CheckResult）。"""
    import updater_core as core  # noqa: PLC0415 —— 避免 core ←→ engine 循环

    url = str(item.get("url") or "").strip()
    if not url:
        return core.CheckResult(error="本机片源没填目录地址（index.json）")
    if not is_loopback(url):
        return core.CheckResult(error=f"本机片源只接受回环地址（127.0.0.1 / localhost）：{url}")
    try:
        payload = _get(url).json()
    except Exception as exc:  # noqa: BLE001
        return core.CheckResult(error=f"本机片源读取失败：{exc}")
    if not isinstance(payload, dict):
        return core.CheckResult(error="本机片源的 index.json 不是对象")

    eps: list = []
    for raw in payload.get("episodes") or []:
        if not isinstance(raw, dict):
            continue
        try:
            no = int(raw.get("no") or 0)
        except (TypeError, ValueError):
            no = 0
        link = str(raw.get("url") or "").strip()
        if no <= 0 or not link:
            continue
        if not is_loopback(link):
            return core.CheckResult(error=f"第 {no} 集的地址不是本机地址，拒绝下载：{link}")
        try:
            duration = int(raw.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        eps.append(core.EpisodeRef(index=no, name=str(raw.get("name") or f"第{no}集"),
                                   url=link, duration=duration))
    if not eps:
        return core.CheckResult(error="本机片源里一集都没解析出来")
    eps.sort(key=lambda e: int(e.index))
    season = str(payload.get("season") or "第一季")
    title = str(payload.get("title") or item.get("name") or "")
    note = f"[本机片源] {season} 共 {len(eps)} 集，最新第 {eps[-1].index} 集"
    return core.CheckResult(latest=int(eps[-1].index), episodes=eps, title=title,
                            note=note, source_id=SOURCE_ID, source_url=url,
                            source_title=title)


def _hls_to_mp4(m3u8_url: str, dest: Path, ffmpeg: str) -> None:
    """明文 HLS → mp4：分片顺序落一个 .ts，再流复制封装成 mp4。"""
    text = _get(m3u8_url, timeout=(5, 30)).text
    lines = [ln.strip() for ln in str(text).splitlines()]
    if any(ln.startswith("#EXT-X-STREAM-INF") for ln in lines):
        for index, line in enumerate(lines):
            if not line.startswith("#EXT-X-STREAM-INF"):
                continue
            for nxt in lines[index + 1:]:
                if nxt and not nxt.startswith("#"):
                    _hls_to_mp4(urljoin(m3u8_url, nxt), dest, ffmpeg)
                    return
        raise RuntimeError("主播放列表里没有变体地址")
    if any(ln.startswith("#EXT-X-KEY") and "METHOD=NONE" not in ln for ln in lines):
        raise RuntimeError("本机片源的加密 HLS 不在支持范围（夹具一律明文）")
    segs = [urljoin(m3u8_url, ln) for ln in lines if ln and not ln.startswith("#")]
    if not segs:
        raise RuntimeError("m3u8 里没有分片地址")

    ts = dest.with_name(dest.name + ".ts.part")
    try:
        with open(ts, "wb") as fh:
            for seg in segs:
                fh.write(_get(seg, timeout=(10, 60)).content)
        cmd = [ffmpeg, "-y", "-v", "error", "-f", "mpegts", "-i", str(ts),
               "-c", "copy", "-movflags", "+faststart", "-f", "mp4", str(dest)]
        proc = subprocess.run(cmd, capture_output=True, timeout=600)
        if proc.returncode != 0:
            tail = (proc.stderr or b"")[-300:].decode("utf-8", "replace")
            raise RuntimeError(f"HLS 转封装失败：{tail}")
    finally:
        with contextlib.suppress(OSError):
            ts.unlink()


def _file_to(url: str, dest: Path) -> None:
    """直链 mp4：流式落盘到 .part。"""
    resp = _get(url, timeout=(10, 120))
    try:
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(1 << 16):
                if chunk:
                    fh.write(chunk)
    finally:
        with contextlib.suppress(Exception):
            resp.close()


def download(item: dict, targets: list, cfg: dict, log=print, progress=None) -> list[Path]:
    """按集下载素材，返回落盘路径（命名与真实源一致：`剧名-集数.mp4`）。

    多集并行与真实源同一条路：`updater_core._download_episodes`（并行度取
    `settings.episode_parallel`，失败不连坐，进度按集汇总）。这条源的存在意义
    就是让 e2e 验证走和线上完全一样的下载/合并/入库代码，所以这里不另写一套。
    """
    import updater_core as core  # noqa: PLC0415

    settings = cfg.get("settings") or {}
    material_dir = Path(item.get("material_dir") or settings.get("material_dir")
                        or core.TOOL_DIR)
    material_dir.mkdir(parents=True, exist_ok=True)
    name = core.safe_name(str(item.get("name") or "未命名"))
    ffmpeg, _probe = core.ffmpeg_paths(cfg)

    def worker(ep, tick) -> Path:
        target = material_dir / f"{name}-{int(ep.index)}.mp4"
        if target.exists() and target.stat().st_size >= MEDIA_MIN_BYTES:
            log(f"  第 {ep.index} 集已在素材目录，跳过下载")
            tick(1.0, f"第 {ep.index} 集已存在")
            return target
        tick(0.02, f"第 {ep.index} 集 下载中")
        log(f"  下载第 {ep.index} 集：{Path(urlsplit(ep.url).path).name}")
        part = target.with_name(target.name + ".part")
        try:
            if ".m3u8" in urlsplit(ep.url).path.lower():
                _hls_to_mp4(ep.url, part, ffmpeg)
            else:
                _file_to(ep.url, part)
            size = part.stat().st_size if part.exists() else 0
            if size < MEDIA_MIN_BYTES:
                raise RuntimeError(f"第 {ep.index} 集文件过小（{size} 字节），可能没下全")
            os.replace(part, target)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"第 {ep.index} 集下载失败：{exc}") from exc
        finally:
            with contextlib.suppress(OSError):
                if part.exists():
                    part.unlink()
        tick(1.0, f"第 {ep.index} 集完成")
        log(f"  第 {ep.index} 集完成：{target.name}"
            f"（{core.human_size(target.stat().st_size)}）")
        return target

    return core._download_episodes(item, targets, cfg, log, progress, worker, label="下载")
