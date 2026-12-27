"""文件落位的公共规则（P5 / T5.3、T5.4）。

改造前"把文件放到目标位置"这件事分散在六处 `os.replace`，每处都默认
"目标不存在"。真遇到目标已存在、或源与目标不在同一块盘时就会出事：
- 同盘但目标已被别的文件占用 → 静默覆盖别人的文件；
- 跨盘 → `os.replace` 抛 `OSError [WinError 17]`（系统无法将文件移到不同的磁盘驱动器），
  而临时文件还留在原处，看起来像"下载成功但没落位"。

这里只提供三件纯函数式的东西，不碰数据库、不做业务判断：
`same_file`、`unique_path`、`safe_replace`。是否允许覆盖由调用方决定。
"""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path
from typing import Optional

COPY_SUFFIX = ".copying"
MAX_UNIQUE = 999


def same_file(a, b) -> bool:
    """两个路径是否指向同一个磁盘文件（任一不存在时按规范化路径比较）。"""
    if a is None or b is None:
        return False
    pa, pb = Path(a), Path(b)
    try:
        return pa.exists() and pb.exists() and os.path.samefile(pa, pb)
    except OSError:
        return os.path.normcase(os.path.abspath(pa)) == os.path.normcase(os.path.abspath(pb))


def unique_path(target) -> Path:
    """给一个不冲突的路径：`名字.mp4` → `名字_1.mp4` → `名字_2.mp4` …

    文件不存在时原样返回。只处理"文件"层面的冲突，不做"是否允许覆盖"的判断。
    """
    target = Path(target)
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    for index in range(1, MAX_UNIQUE + 1):
        candidate = target.with_name(f"{stem}_{index}{suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"{target} 的同名文件太多，找不到可用的唯一名")


def _same_volume(a: Path, b: Path) -> bool:
    """源与目标是否在同一块盘。Windows 比盘符，其它平台比 st_dev。"""
    drive_a = os.path.splitdrive(str(a))[0]
    drive_b = os.path.splitdrive(str(b))[0]
    if drive_a or drive_b:
        return drive_a.lower() == drive_b.lower()
    try:
        return os.stat(str(a)).st_dev == os.stat(str(b.parent)).st_dev
    except OSError:
        return False


def safe_replace(source, target, verify: bool = True) -> str:
    """把 source 放到 target。同盘用原子 rename，跨盘用「复制 → 校验 → 删源」。

    返回 "replace" 或 "copy"，供调用方写进文件操作记录。
    任何一步失败都抛异常：调用方负责保留源文件并把操作记成 FAILED。
    """
    source, target = Path(source), Path(target)
    if not source.exists():
        raise FileNotFoundError(str(source))
    target.parent.mkdir(parents=True, exist_ok=True)

    if _same_volume(source, target):
        os.replace(source, target)
        return "replace"

    staging = target.with_name(target.name + COPY_SUFFIX)
    with contextlib.suppress(OSError):
        staging.unlink()
    try:
        shutil.copyfile(source, staging)
        source_size = source.stat().st_size
        staged_size = staging.stat().st_size
        if source_size != staged_size:
            raise OSError(f"跨盘复制后大小不一致：{source_size} → {staged_size}")
        if verify:
            # 复制完再读头尾各一块，避免"大小对但内容是空洞"的稀疏文件假通过
            block = 64 * 1024
            with open(staging, "rb") as fh:
                if not fh.read(block):
                    raise OSError("跨盘复制后目标文件读不出内容")
                if staged_size > block:
                    fh.seek(max(0, staged_size - block))
                    if not fh.read(block):
                        raise OSError("跨盘复制后目标文件尾部读不出内容")
        os.replace(staging, target)
    except Exception:
        with contextlib.suppress(OSError):
            staging.unlink()
        raise
    # 目标已就位、字节已核对，才允许删源——顺序反了就等于丢文件
    source.unlink()
    return "copy"


def replace_report(mode: str) -> str:
    """写日志用的中文说明。"""
    return "跨盘复制后替换" if mode == "copy" else "同盘原子替换"


def disk_free(path) -> Optional[int]:
    try:
        return shutil.disk_usage(str(Path(path))).free
    except OSError:
        return None
