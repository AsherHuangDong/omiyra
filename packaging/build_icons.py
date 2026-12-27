# -*- coding: utf-8 -*-
"""己间 OMIYRA · 界面图标生成（构建期脚本，运行时不依赖 PIL）

PIL 的 line 没有抗锯齿，直接画 16px 会出毛刺，所以按 4 倍超采样再 LANCZOS 缩回：
所有图标都定义在 16×16 的设计网格上，`Pen` 负责网格 → 画布换算。

输出 `assets/icons/<name>_<color>_<size>.png`（6 色 × 2 尺寸）。
运行时只 `tk.PhotoImage(file=...)`（见 `ui/icons.py`），
打包后的机器不需要 Pillow。

用法：
    python packaging\\build_icons.py          # 生成/覆盖全部图标
    python packaging\\build_icons.py --list   # 只列图标名
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "icons"

SS = 4          # 超采样倍数
GRID = 16       # 设计网格
PAD = 1         # 画布每边留 1px，避免细线贴边被裁

COLORS = {
    "ink": "#3A4459",
    "dim": "#6B7484",
    "white": "#FFFFFF",
    "light": "#C6D3E4",
    "brand": "#2A4C86",
    "danger": "#A63F35",
}
SIZES = (18, 36)


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


class Pen:
    """在超采样画布上画线；坐标一律用 16 网格，内部按画布实际尺寸换算。"""

    def __init__(self, draw: ImageDraw.ImageDraw, size: int, color: str) -> None:
        self.d = draw
        self.k = (size - 2 * PAD) / GRID      # 网格 → 画布
        self.off = PAD
        self.w = max(1, int(round(1.5 * self.k * SS)))
        self.c = _rgb(color)

    def _pt(self, x: float, y: float) -> tuple[float, float]:
        return ((self.off + x * self.k) * SS, (self.off + y * self.k) * SS)

    def line(self, *pts: tuple[float, float]) -> None:
        xy = [self._pt(x, y) for x, y in pts]
        self.d.line(xy, fill=self.c, width=self.w, joint="curve")
        r = self.w / 2.0
        for x, y in (xy[0], xy[-1]):
            self.d.ellipse((x - r, y - r, x + r, y + r), fill=self.c)

    def circle(self, cx: float, cy: float, r: float, fill: bool = False) -> None:
        box = (*self._pt(cx - r, cy - r), *self._pt(cx + r, cy + r))
        if fill:
            self.d.ellipse(box, fill=self.c)
        else:
            self.d.ellipse(box, outline=self.c, width=self.w)

    def rect(self, x0: float, y0: float, x1: float, y1: float, fill: bool = False) -> None:
        box = (*self._pt(x0, y0), *self._pt(x1, y1))
        if fill:
            self.d.rectangle(box, fill=self.c)
        else:
            self.d.rectangle(box, outline=self.c, width=self.w)

    def poly(self, pts: list[tuple[float, float]]) -> None:
        self.d.polygon([self._pt(x, y) for x, y in pts], fill=self.c)


# ---------------------------------------------------------------- 图标画法
def i_scan(p: Pen) -> None:
    """扫描：四角括号（与品牌角线同构）+ 一条扫描线。"""
    a, b, arm = 2.5, 13.5, 3.0
    p.line((a, a + arm), (a, a), (a + arm, a))
    p.line((b - arm, a), (b, a), (b, a + arm))
    p.line((b, b - arm), (b, b), (b - arm, b))
    p.line((a + arm, b), (a, b), (a, b - arm))
    p.line((5.4, 8), (10.6, 8))


def i_sparkle(p: Pen) -> None:
    """自动匹配：一大一小两颗星，表示"去找"。"""
    def star(cx: float, cy: float, r: float) -> None:
        p.line((cx, cy - r), (cx, cy + r))
        p.line((cx - r, cy), (cx + r, cy))
        d = r * .5
        p.line((cx - d, cy - d), (cx + d, cy + d))
        p.line((cx - d, cy + d), (cx + d, cy - d))
    star(6.6, 9.4, 4.4)
    star(11.9, 4.7, 2.1)


def i_plus(p: Pen) -> None:
    p.line((8, 3.8), (8, 12.2))
    p.line((3.8, 8), (12.2, 8))


def i_play(p: Pen) -> None:
    p.poly([(5.6, 3.6), (12.4, 8), (5.6, 12.4)])


def i_eye(p: Pen) -> None:
    p.line((2.4, 8), (5.2, 4.8), (10.8, 4.8), (13.6, 8))
    p.line((2.4, 8), (5.2, 11.2), (10.8, 11.2), (13.6, 8))
    p.circle(8, 8, 1.9)


def i_stop(p: Pen) -> None:
    p.rect(4.8, 4.8, 11.2, 11.2)


def i_folder(p: Pen) -> None:
    p.line((2.6, 4.8), (6.2, 4.8), (7.4, 6.2), (13.4, 6.2))
    p.line((13.4, 6.2), (13.4, 12), (2.6, 12), (2.6, 4.8))


def i_search(p: Pen) -> None:
    p.circle(7.0, 7.0, 4.0)
    p.line((10.0, 10.0), (13.2, 13.2))


def i_info(p: Pen) -> None:
    p.circle(8, 8, 5.4)
    p.line((8, 7.4), (8, 11.0))
    p.circle(8, 5.0, .8, fill=True)


def i_gear(p: Pen) -> None:
    p.circle(8, 8, 2.5)
    for i in range(8):
        ang = i * math.pi / 4
        p.line((8 + 4.1 * math.cos(ang), 8 + 4.1 * math.sin(ang)),
               (8 + 5.8 * math.cos(ang), 8 + 5.8 * math.sin(ang)))


def i_close(p: Pen) -> None:
    p.line((4.8, 4.8), (11.2, 11.2))
    p.line((11.2, 4.8), (4.8, 11.2))


def i_clock(p: Pen) -> None:
    p.circle(8, 8, 5.4)
    p.line((8, 5.0), (8, 8), (10.4, 9.2))


def i_chevron(p: Pen) -> None:
    p.line((4.8, 6.4), (8, 9.6), (11.2, 6.4))


ICONS = {
    "scan": i_scan, "sparkle": i_sparkle, "plus": i_plus, "play": i_play,
    "eye": i_eye, "stop": i_stop, "folder": i_folder, "search": i_search,
    "info": i_info, "gear": i_gear, "close": i_close, "clock": i_clock,
    "chevron": i_chevron,
}


def build_one(name: str, color: str, size: int) -> Image.Image:
    box = size * SS
    img = Image.new("RGBA", (box, box), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    ICONS[name](Pen(d, size, color))
    return img.resize((size, size), Image.LANCZOS)


def main(argv: list[str]) -> int:
    if "--list" in argv:
        print(" ".join(ICONS))
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    n = 0
    for name in ICONS:
        for cname, cval in COLORS.items():
            for size in SIZES:
                build_one(name, cval, size).save(OUT / f"{name}_{cname}_{size}.png")
                n += 1
    print(f"写出 {n} 个图标 -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
