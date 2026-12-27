# -*- coding: utf-8 -*-
"""生成「己间 OMIYRA」客户端图标（多尺寸 ICO + PNG + SVG 源）

为什么不用仓库里那张旧图（icon.ico）：
旧图其实是 PNG 改名（文件头 89 50 4E 47），1254×1254、无透明通道，画面是
深色圆角块 + 蓝紫渐变播放三角。品牌规范 `01` 明确禁止两件事：
5.2「直接使用播放按钮作为唯一创意」「过度复杂的渐变」，
6「不应将带白色展示背景的效果图直接当作透明图标源文件」。
所以按 01 §5.1 的方向重新构型：一个有边界但不封闭的个人空间 + 内部核心单元。

构型（全部为几何图形，可由代码复现，不是生成式图片）：
- 深墨黑 #17191D 圆角方块打底（Windows 图标习惯，任何壁纸上都清晰）
- 暖白 #F5F5F2 的四段角线，四边中点留空 → 边界存在但不封闭
- 正中心一个实心小方块 → 空间里有一个核心单元
- 全部对齐到中轴，不依赖细线、渐变、阴影

尺寸策略：线宽和臂长按目标像素计算，保证 16×16 下仍是 2 px 实线，
不会像按大图缩小的方案那样糊成一片。

用法：
    python packaging\\build_icon.py
产物：
    assets\\omiyra.ico          7 档（16/24/32/48/64/128/256）
    assets\\omiyra-256.png      预览
    assets\\omiyra-dark.png     透明底 + 深色线条（浅色背景用）
    assets\\omiyra-light.png    透明底 + 暖白线条（深色背景用）
    assets\\omiyra.svg          矢量源
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"

INK = (0x17, 0x19, 0x1D, 255)      # 深墨黑
PAPER = (0xF5, 0xF5, 0xF2, 255)    # 暖白
SIZES = (16, 24, 32, 48, 64, 128, 256)
SS = 4                              # 超采样倍数，缩小时拿到抗锯齿

# 比例（都以画布边长为 1）
BG_RADIUS = 0.22
FRAME_INSET = 0.215
ARM = 0.235
STROKE = 0.062
CORE = 0.190


def _rounded_line(d: ImageDraw.ImageDraw, x1: float, y1: float, x2: float, y2: float,
                  w: float, color) -> None:
    """圆头线段：细长圆角矩形 + 两端圆点。Pillow 的 line 没有 cap，只能自己拼。

    坐标可能是反向的（左上角的臂朝右、右下角的臂朝左），先归一化再画。
    """
    r = w / 2.0
    x0, x1s = min(x1, x2), max(x1, x2)
    y0, y1s = min(y1, y2), max(y1, y2)
    d.rounded_rectangle([x0 - r, y0 - r, x1s + r, y1s + r], radius=r, fill=color)
    for (cx, cy) in ((x1, y1), (x2, y2)):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)


def render(size: int, *, plate: bool, fg=PAPER, bg=INK, compact: bool | None = None) -> Image.Image:
    """画一张 `size` 见方的图标。plate=True 时带圆角底色块。

    `compact`（默认 <=24 自动开）：小尺寸下四个缺口会糊成噪点，改成完整方框、
    线条加粗、中心块放大——仍是"空间 + 单元"，但 16×16 才看得出形状。
    这是图标设计的常规做法，不是两种不同的图形。
    """
    if compact is None:
        compact = size <= 24
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if plate:
        d.rounded_rectangle([0, 0, s - 1, s - 1], radius=s * BG_RADIUS, fill=bg)

    # 线宽至少 2 个目标像素，否则 16×16 会消失
    w = max(s * (0.072 if compact else STROKE), 2 * SS)
    inset = s * (0.170 if compact else FRAME_INSET)
    far = s - inset
    arm = (far - inset) if compact else s * ARM

    for (cx, cy, sx, sy) in ((inset, inset, 1, 1), (far, inset, -1, 1),
                             (inset, far, 1, -1), (far, far, -1, -1)):
        _rounded_line(d, cx, cy, cx + sx * arm, cy, w, fg)
        _rounded_line(d, cx, cy, cx, cy + sy * arm, w, fg)

    c = s / 2.0
    half = s * (0.250 if compact else CORE) / 2.0
    d.rounded_rectangle([c - half, c - half, c + half, c + half],
                        radius=s * 0.030, fill=fg)
    return img.resize((size, size), Image.LANCZOS)


def build_svg() -> str:
    """同一构型的矢量源（画布 256，坐标与位图一致）。"""
    s = 256.0
    w = s * STROKE
    arm = s * ARM
    inset = s * FRAME_INSET
    far = s - inset
    c = s / 2.0
    half = s * CORE / 2.0
    lines = []
    for (cx, cy, sx, sy) in ((inset, inset, 1, 1), (far, inset, -1, 1),
                             (inset, far, 1, -1), (far, far, -1, -1)):
        lines.append(f'  <line x1="{cx:g}" y1="{cy:g}" x2="{cx + sx * arm:g}" y2="{cy:g}"/>')
        lines.append(f'  <line x1="{cx:g}" y1="{cy:g}" x2="{cx:g}" y2="{cy + sy * arm:g}"/>')
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- 己间 OMIYRA 客户端图标 · 几何构型（非生成式图片）
     有边界但不封闭的个人空间 + 内部核心单元；四边中点留空表示"不封闭"。
     色值取自 docs/01 §7：深墨黑 #17191D / 暖白 #F5F5F2 -->
<svg xmlns="http://www.w3.org/2000/svg" width="{s:g}" height="{s:g}" viewBox="0 0 {s:g} {s:g}">
  <rect x="0" y="0" width="{s:g}" height="{s:g}" rx="{s * BG_RADIUS:g}" fill="#17191D"/>
  <g stroke="#F5F5F2" stroke-width="{w:g}" stroke-linecap="round">
{chr(10).join(lines)}
  </g>
  <rect x="{c - half:g}" y="{c - half:g}" width="{half * 2:g}" height="{half * 2:g}"
        rx="{s * 0.030:g}" fill="#F5F5F2"/>
</svg>
"""


def write_ico(path: Path, frames: list[tuple[int, Image.Image]]) -> None:
    """自己拼 ICO 文件。

    为什么不用 PIL 的 `save(sizes=...)`：那个接口只吃一张大图，内部自己缩小，
    会把小尺寸的"简化构型"整个丢掉（16×16 就糊成噪点）。
    这里每档都是单独渲染的真实像素，按 ICO 规范写成 PNG 负载（Vista 以后支持）。
    """
    import io
    import struct

    blobs: list[tuple[int, bytes]] = []
    for n, im in frames:
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        blobs.append((n, buf.getvalue()))

    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = b""
    data = b""
    for n, blob in blobs:
        side = 0 if n >= 256 else n      # 0 表示 256
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32,
                               len(blob), offset + len(data))
        data += blob
    path.write_bytes(header + entries + data)


def main(argv=None) -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    frames = [(n, render(n, plate=True)) for n in SIZES]
    ico = OUT / "omiyra.ico"
    write_ico(ico, frames)
    frames[-1][1].save(OUT / "omiyra-256.png")

    render(1024, plate=False, fg=INK).save(OUT / "omiyra-dark.png")
    render(1024, plate=False, fg=PAPER).save(OUT / "omiyra-light.png")
    (OUT / "omiyra.svg").write_text(build_svg(), encoding="utf-8")

    # 自检：文件头、档数、每档真实像素
    head = ico.read_bytes()[:4]
    if head != b"\x00\x00\x01\x00":
        print(f"失败：ICO 文件头不对 {head!r}", file=sys.stderr)
        return 1
    with Image.open(ico) as im:
        got = sorted({s[0] for s in im.info.get("sizes", set())})
    print(f"ICO 头 OK：{head.hex(' ')}")
    print(f"档位：{got}")
    missing = [n for n in SIZES if n not in got]
    if missing:
        print(f"失败：缺尺寸 {missing}", file=sys.stderr)
        return 1
    for p in ("omiyra.ico", "omiyra-256.png", "omiyra-dark.png",
              "omiyra-light.png", "omiyra.svg"):
        print(f"  {p}  {(OUT / p).stat().st_size} B")
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
