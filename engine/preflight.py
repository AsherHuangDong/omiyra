# -*- coding: utf-8 -*-
"""环境自检：跑一轮之前，先看清需要的程序都在不在。

己间 OMIYRA 不自己实现下载器和合并器，它串四个外部东西：
聚合影库（找新集）、tdl / tgsearch（Telegram 频道）、VideoMerger（增量合并）、
ffmpeg + ffprobe（封装与时长校验）。这些路径在 `updater_core` 里是"同级目录 → 常见盘"
依次探测出来的，换台机器常常只剩一个默认值，用户就只能从运行报错里猜缺了什么。

这份模块把探测结果整理成一张"体检单"：每项给出 作用 / 现在的路径 / 在不在 / 缺了怎么办。
GUI 首次启动向导、CLI（`OMIYRA.exe --preflight`）和安装排查三处共用同一份结果——
所以这里只读不写，不做任何修复动作，免得三处行为各不相同。
"""
from __future__ import annotations

from pathlib import Path


def _row(key: str, label: str, role: str, path, hint: str, required: bool) -> dict:
    p = Path(str(path)) if path else None
    return {
        "key": key,
        "label": label,
        "role": role,
        "path": str(p) if p else "",
        "exists": bool(p and p.exists()),
        "required": bool(required),
        "hint": hint,
    }


def probe(cfg: dict | None = None, core=None) -> list[dict]:
    """返回环境体检单（按"先关键后可选"排序）。

    cfg 用现在的配置；缺项时退回 `default_config()` 的默认值。
    任何一项缺失都不抛异常：这是"体检"，不是"启动前置条件"。
    """
    if core is None:  # 允许测试里传入假的 core，避免 import 整个引擎
        import updater_core as core

    settings = (cfg or {}).get("settings") or {}
    s = settings

    rows = [
        _row("ffmpeg", "ffmpeg", "把新集封装/合并成 mp4",
             s.get("ffmpeg") or core.FFMPEG_DEFAULT,
             "在「设置」里填 ffmpeg.exe 的完整路径；缺它就无法合并新集", True),
        _row("ffprobe", "ffprobe", "校验成片时长、探测规格",
             s.get("ffprobe") or core.FFPROBE_DEFAULT,
             "与 ffmpeg 同目录，通常一起装（ffmpeg 完整包自带）", True),
        _row("videomerger", "VideoMerger", "增量合并（复用它的 merge_core）",
             core.VIDEOMERGER_DIR,
             "放置到程序目录同级，或设环境变量 VIDEO_UPDATER_VIDEOMERGER_DIR", True),
        _row("juhe", "聚合影库", "到短剧站点找新集",
             core.JUHE_DIR,
             "放置到程序目录同级，或设环境变量 VIDEO_UPDATER_JUHE_DIR", True),
        _row("tdl", "tdl", "从 Telegram 频道下载",
             s.get("tdl_exe") or core.TDL_EXE,
             "没有 Telegram 片源时可以不管；需要时填 tdl.exe 路径", False),
        _row("tgsearch", "tgsearch", "频道内按剧名搜索",
             s.get("tgsearch_exe") or core.TGSEARCH_EXE,
             "Telegram 下载器自带；没有 Telegram 片源时可以不管", False),
        _row("library_dir", "成片目录", "已合成好的剧集放在这里",
             s.get("library_dir"),
             "在界面顶部「成片目录」选一个真实存在的文件夹", True),
        _row("material_dir", "素材目录", "下载回来的新集先落这里",
             s.get("material_dir"),
             "在界面顶部「素材目录」选一个真实存在的文件夹", False),
    ]
    return rows


def missing(cfg: dict | None = None, core=None) -> list[dict]:
    """只返回必需但缺失的项，给"能不能开跑"的判断用。"""
    return [r for r in probe(cfg, core=core) if r["required"] and not r["exists"]]


def summary(cfg: dict | None = None, core=None) -> str:
    """一行结论，用于状态栏/日志。"""
    rows = probe(cfg, core=core)
    bad = [r for r in rows if not r["exists"]]
    if not bad:
        return f"环境检查通过：{len(rows)} 项都在"
    names = "、".join(r["label"] for r in bad)
    hard = [r for r in bad if r["required"]]
    tail = "（其中必需项缺失，追更会跑不起来）" if hard else "（可选）"
    return f"环境检查：{len(bad)} 项没找到 —— {names}{tail}"


def render_text(rows: list[dict]) -> str:
    """纯文本表格，CLI 与日志用（不依赖 UI）。"""
    lines = []
    for r in rows:
        mark = "OK " if r["exists"] else ("缺 " if r["required"] else "可选缺")
        lines.append(f"[{mark}] {r['label']} · {r['role']}")
        lines.append(f"        路径：{r['path'] or '（未配置）'}")
        if not r["exists"]:
            lines.append(f"        怎么补：{r['hint']}")
    return "\n".join(lines)
