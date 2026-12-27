"""文件校验（P5 / T5.1）。

只看文件本身：存在 / 非零 / 可读 / 时长 / 可选 SHA-256。
不做任何修改、不删不移；判定结果统一成一个 dict，引擎和界面共用，
写进索引库由 `storage.library.record_verify` 负责。

为什么单独一个模块：改造前"校验"散在三处——合并后交给
`merge_core.verify_output`（比帧数/时长/空隙），下载后只有一句
"小于 1MB 就算不完整"。两者口径不同，出错时也说不清到底哪一项没过。
这里把"磁盘上这个文件能不能用"收敛成一套判定，合并与下载都调它。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Optional

MIN_BYTES = 1024              # 通用下限：1 KB 以下基本不可能是有效视频
PROBE_TIMEOUT = 25.0
DURATION_TOLERANCE = 1.0      # 与期望时长允许的差（秒）
READ_BLOCK = 64 * 1024
HASH_BLOCK = 1024 * 1024

# 判定结果。前四个是"文件能不能用"，后两个是"内容对不对"。
OK = "OK"
MISSING = "MISSING"
ZERO_BYTES = "ZERO_BYTES"
UNREADABLE = "UNREADABLE"
NO_DURATION = "NO_DURATION"
DURATION_MISMATCH = "DURATION_MISMATCH"

LABELS = {
    OK: "通过",
    MISSING: "文件不存在",
    ZERO_BYTES: "文件为空或过小",
    UNREADABLE: "文件读不出来",
    NO_DURATION: "读不到时长",
    DURATION_MISMATCH: "时长与预期不符",
}


def readable(path: Path, block: int = READ_BLOCK) -> bool:
    """头尾各读一块：能抓到权限问题，也能抓到"文件在、但尾部是空的"。"""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size <= 0:
        return False
    try:
        with open(path, "rb") as fh:
            head = fh.read(block)
            if not head:
                return False
            if size > block:
                fh.seek(max(0, size - block))
                if not fh.read(block):
                    return False
    except OSError:
        return False
    return True


def sha256_file(path: Path) -> str:
    """整文件 SHA-256。大文件会慢，只在明确需要时调用。"""
    digest = hashlib.sha256()
    with open(Path(path), "rb") as fh:
        while True:
            chunk = fh.read(HASH_BLOCK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def probe_duration(path: Path, ffprobe: str, timeout: float = PROBE_TIMEOUT) -> tuple[Optional[float], str]:
    """返回 (时长秒, 失败原因)。ffprobe 不可用或读不出来都返回 (None, 原因)。

    注意：本地哈希不能证明与远端一致，时长也一样——它只证明"这个文件自己
    是完整的、能播的"。判断"是不是比旧成片长"仍要用合并前的口径。
    """
    if not ffprobe or not Path(ffprobe).exists():
        return None, "ffprobe 不可用"
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json",
             "-show_entries", "format=duration", str(path)],
            capture_output=True, timeout=timeout,
            # 无控制台：界面里每校验一集都会调它，不藏窗口就会闪一下黑框
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"ffprobe 调用失败：{type(exc).__name__}"
    if out.returncode != 0:
        return None, "ffprobe 返回非 0"
    try:
        data = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
        value = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None, "ffprobe 输出无法解析"
    if value <= 0:
        return None, "时长为 0"
    return value, ""


def verify_file(path, ffprobe: str = "", min_bytes: int = MIN_BYTES,
                expected_duration: Optional[float] = None,
                duration_tolerance: float = DURATION_TOLERANCE,
                want_sha: bool = False, require_duration: bool = False) -> dict:
    """校验一个文件，返回判定 dict（永不抛异常）。

    `require_duration=True` 用于视频文件：读不到时长就算不过（能读到 0 字节
    却读不到时长的，多半是下载被截断）。`expected_duration` 给定时比对。
    """
    path = Path(path)
    result = {
        "path": str(path),
        "ok": False,
        "status": MISSING,
        "reasons": [],
        "exists": False,
        "size": 0,
        "readable": False,
        "duration": None,
        "sha256": None,
        "expected_duration": expected_duration,
        "detail": "",
    }

    if not path.exists():
        result["reasons"].append(MISSING)
        result["detail"] = f"{path.name}：文件不存在"
        return result
    result["exists"] = True
    try:
        result["size"] = path.stat().st_size
    except OSError:
        result["reasons"].append(UNREADABLE)
        result["status"] = UNREADABLE
        result["detail"] = f"{path.name}：读不到文件大小"
        return result

    if result["size"] < max(1, int(min_bytes)):
        result["reasons"].append(ZERO_BYTES)
        result["status"] = ZERO_BYTES
        result["detail"] = f"{path.name}：只有 {result['size']} 字节"
        return result

    result["readable"] = readable(path)
    if not result["readable"]:
        result["reasons"].append(UNREADABLE)
        result["status"] = UNREADABLE
        result["detail"] = f"{path.name}：文件读不出来（可能被占用或无权限）"
        return result

    if require_duration or expected_duration is not None:
        duration, why = probe_duration(path, ffprobe)
        result["duration"] = duration
        if duration is None:
            result["reasons"].append(NO_DURATION)
            result["status"] = NO_DURATION
            result["detail"] = f"{path.name}：{why or '读不到时长'}"
            return result

    if expected_duration is not None and result["duration"] is not None:
        gap = abs(float(result["duration"]) - float(expected_duration))
        if gap > float(duration_tolerance):
            result["reasons"].append(DURATION_MISMATCH)
            result["status"] = DURATION_MISMATCH
            result["detail"] = (f"{path.name}：时长 {result['duration']:.1f}s 与预期 "
                                f"{float(expected_duration):.1f}s 差 {gap:.1f}s")
            return result

    if want_sha:
        try:
            result["sha256"] = sha256_file(path)
        except OSError:
            result["reasons"].append(UNREADABLE)
            result["status"] = UNREADABLE
            result["detail"] = f"{path.name}：算哈希时读失败"
            return result

    result["ok"] = True
    result["status"] = OK
    size_text = f"{result['size'] / 1024 / 1024:.1f}MB"
    if result["duration"]:
        result["detail"] = f"{path.name}：{size_text} · {result['duration']:.1f}s · 校验通过"
    else:
        result["detail"] = f"{path.name}：{size_text} · 校验通过"
    return result


def summarise(result: dict) -> str:
    """给日志用的一句话。"""
    if not isinstance(result, dict):
        return "校验结果无效"
    label = LABELS.get(str(result.get("status")), str(result.get("status")))
    detail = str(result.get("detail") or "").strip()
    return f"{label}{('｜' + detail) if detail else ''}"
