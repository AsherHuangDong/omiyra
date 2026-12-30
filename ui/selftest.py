# -*- coding: utf-8 -*-
"""界面自检：量「有没有被裁」+ 当场截图（给 DPI 三档验收用，也给回归测试用）。

两个能力：
1. `scan(root)`：走一遍控件树，把**实际分配 px 小于请求 px**的控件列出来（就是被裁），
   再查同一父容器里兄弟控件是否互相压住。返回可直接断言的 dict。
2. `capture(root, path)`：在**本进程内**用 PrintWindow 抓自己窗口的客户区存 PNG。
   为什么不在外面抓：窗口可能开在隔离桌面（PIP）上，外部 `EnumWindows` 看不见它；
   同进程抓不受桌面影响，也不用把窗口拉到前台。

只读，不改界面状态；不给生产代码用，只有 `--ui-selftest/--shot` 和测试会调。
"""
from __future__ import annotations

import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path
from typing import Any

# 这些控件天生"分配多少画多少"，比请求小不算裁
_SKIP_CLASSES = {
    "Tk", "Toplevel", "Canvas", "Text", "Treeview", "Scrollbar", "TScrollbar",
    "Listbox", "Frame", "TFrame", "Panedwindow", "TPanedwindow", "TkFrame",
}


def _walk(widget) -> list:
    out = [widget]
    for child in widget.winfo_children():
        out.extend(_walk(child))
    return out


def _cls(widget) -> str:
    try:
        return str(widget.winfo_class())
    except Exception:  # noqa: BLE001
        return "?"


def _path(widget) -> str:
    try:
        return str(widget)
    except Exception:  # noqa: BLE001
        return "?"


def _text(widget) -> str:
    """控件上写的字（写 textvariable 的取变量值），只取前 60 字。"""
    try:
        var = widget.cget("textvariable")
    except Exception:  # noqa: BLE001
        var = ""
    if var:
        try:
            return str(widget.getvar(str(var)))[:60]
        except Exception:  # noqa: BLE001
            pass
    try:
        return str(widget.cget("text"))[:60]
    except Exception:  # noqa: BLE001
        return ""


def scan(root, tol: int = 1, min_overlap: int = 16) -> dict[str, Any]:
    """量一遍：被裁的控件 + 互相压住的兄弟控件。"""
    clipped: list[dict[str, Any]] = []
    overlap: list[dict[str, Any]] = []
    total = 0
    for w in _walk(root):
        total += 1
        try:
            if not w.winfo_ismapped():
                continue
        except Exception:  # noqa: BLE001
            continue
        cls = _cls(w)
        if cls in _SKIP_CLASSES:
            continue
        try:
            rw, rh = int(w.winfo_reqwidth()), int(w.winfo_reqheight())
            aw, ah = int(w.winfo_width()), int(w.winfo_height())
        except Exception:  # noqa: BLE001
            continue
        if aw <= 2 or ah <= 2:
            # 已映射却只剩 1~2px：不是"还没布局"，是被兄弟挤没了（比小一点更严重）。
            # 真没布局的控件 winfo_ismapped() 为 0，上面已经跳过。
            if rw > 8 or rh > 8:
                clipped.append({"path": _path(w), "class": cls,
                                "req": [rw, rh], "act": [aw, ah],
                                "need_px": [max(0, rw - aw), max(0, rh - ah)],
                                "text": _text(w),
                                "note": "被挤到只剩 %dx%d" % (aw, ah)})
            continue
        if aw + tol < rw or ah + tol < rh:
            clipped.append({"path": _path(w), "class": cls,
                            "req": [rw, rh], "act": [aw, ah],
                            "need_px": [max(0, rw - aw), max(0, rh - ah)],
                            "text": _text(w)})

    # 兄弟压住：只看同一父容器下直接兄弟，且都可见
    for parent in _walk(root):
        try:
            kids = [k for k in parent.winfo_children() if k.winfo_ismapped()]
        except Exception:  # noqa: BLE001
            continue
        boxes = []
        for k in kids:
            try:
                x, y = k.winfo_rootx(), k.winfo_rooty()
                bw, bh = k.winfo_width(), k.winfo_height()
            except Exception:  # noqa: BLE001
                continue
            if bw <= 2 or bh <= 2:
                continue
            boxes.append((k, x, y, bw, bh))
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                k1, x1, y1, w1, h1 = boxes[i]
                k2, x2, y2, w2, h2 = boxes[j]
                ow = min(x1 + w1, x2 + w2) - max(x1, x2)
                oh = min(y1 + h1, y2 + h2) - max(y1, y2)
                if ow > 0 and oh > 0 and ow * oh >= min_overlap:
                    overlap.append({"a": _path(k1), "b": _path(k2),
                                    "area": int(ow * oh)})

    return {"widgets": total, "clipped": clipped, "overlap": overlap,
            "clipped_count": len(clipped), "overlap_count": len(overlap)}


def dump(report: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def capture(root, path: str | Path) -> dict[str, Any]:
    """本进程内 PrintWindow 抓客户区。返回 {ok, size, path}。"""
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    root.update_idletasks()
    root.update()
    try:
        hwnd = int(root.wm_frame(), 16)
    except Exception:  # noqa: BLE001
        hwnd = int(root.winfo_id())
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = int(rect.right - rect.left), int(rect.bottom - rect.top)
    if w <= 0 or h <= 0:
        return {"ok": False, "size": [w, h], "path": str(path), "error": "窗口尺寸为 0"}

    hdc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mem, bmp)
    ok = user32.PrintWindow(hwnd, mem, 3)          # PW_CLIENTONLY | PW_RENDERFULLCONTENT

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth, bi.biHeight = w, -h
    bi.biPlanes, bi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    got = gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    img.save(out)
    return {"ok": bool(ok) and got == h, "size": [w, h], "path": str(os.fspath(out)),
            "rows": int(got)}
