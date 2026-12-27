# -*- coding: utf-8 -*-
"""己间 OMIYRA · 界面图标加载（运行时只用标准库）

图标由 `packaging/build_icons.py` 在构建期用 PIL 画好，这里是纯 `tk.PhotoImage`
加载 + 缓存，**运行时不依赖 Pillow**。

路径必须跟 `theme.asset_dir()` 一样走 `updater_core.RES_DIR`：onedir 打包后
`ui\\` 在 `_internal\\` 里，用 `__file__` 相对路径会整体错位。
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path

from . import theme as T

_CACHE: dict[tuple[str, str, int], tk.PhotoImage] = {}
_MISS: set[tuple[str, str, int]] = set()

COLORS = {"ink", "dim", "white", "light", "brand", "danger"}
SIZES = (18, 36)


def _icon_dirs() -> list[Path]:
    """图标候选目录：与品牌资源同源，按优先级排。"""
    dirs: list[Path] = []
    for base in T._asset_dirs():     # noqa: SLF001 —— 同包内部复用，不另立一套规则
        cand = base / "icons"
        if cand.is_dir():
            dirs.append(cand)
    return dirs


def pick_size(root: tk.Misc, design_px: int = 16) -> int:
    """按当前 DPI 挑一个现成尺寸：125% 以上的屏用 36，否则 18。"""
    return 36 if T.px(root, design_px) >= 24 else 18


def get(root: tk.Misc, name: str, color: str = "ink",
        size: int | None = None) -> tk.PhotoImage | None:
    """取一枚图标；缺图返回 None（调用方退回纯文字按钮，不报错）。"""
    size = size or pick_size(root)
    if size not in SIZES:
        size = min(SIZES, key=lambda s: abs(s - size))
    if color not in COLORS:
        color = "ink"
    key = (name, color, size)
    if key in _CACHE:
        return _CACHE[key]
    if key in _MISS:
        return None
    for folder in _icon_dirs():
        path = folder / f"{name}_{color}_{size}.png"
        if path.exists():
            try:
                img = tk.PhotoImage(master=root, file=str(path))
            except Exception:  # noqa: BLE001
                break
            _CACHE[key] = img
            return img
    _MISS.add(key)
    return None
