# -*- coding: utf-8 -*-
"""库体检（只读）：把追更清单的「记着的集数」跟磁盘上的成片挨条对一遍。

为什么要有这个：清单里存的是 `have_upto=15` 这种单一水位，它只说明"追到第 15 集"，
并不说明「1–15 集都在同一个文件里」「那个文件还在那个位置」「文件名和条目是同一季」。
v1.8.7 修的季号错绑就是其中一种；这里把所有同族的失配一次性列出来，供人先看再决定。

放在 `engine/` 而不是 `tools/`：界面上的「库体检」按钮要能直接调，
而打包后的 exe 里没有 `tools/` 目录。`tools/audit_library.py` 只是一层命令行壳。

约束：只读。不改清单、不动视频、不写索引库；跑失败也没有副作用。
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import updater_core as core
from engine import episodes
from engine import family as family_mod
from engine import verify as verify_mod

MB = 1024 * 1024

# 成片库里算"视频"的扩展名（孤儿扫描用；跟清单引用做集合差，不靠文件名解析）
VIDEO_EXT = {".mp4", ".mkv", ".ts", ".m2ts", ".avi", ".flv", ".wmv", ".mov", ".m4v", ".rmvb", ".webm"}


def _norm(p) -> str:
    """路径比对用的键：统一反斜杠、统一小写（清单里正反斜杠混写过）。"""
    return str(Path(p)).replace("/", "\\").lower()


def _iter_videos(root: Path):
    """递归列出成片库里的视频文件，跳过隐藏目录与回收站。"""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith(".")
                       and d.lower() not in ("$recycle.bin", "system volume information")]
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() in VIDEO_EXT:
                yield Path(dirpath) / fn

# 类别顺序 = 报告里出现的顺序，从"最该先修"到"只是提示"
ORDER = ["成片失联", "季号不符", "集数不符", "有集数没成片", "集表缺集", "同族重复", "名字对不上",
         "每集太小", "每集太短", "名字读不出集数", "时长读不出",
         "多重绑定", "输出目录不一致", "成片从中途开始"]

TITLES = {
    "成片失联": "成片失联（文件不在了，追更仍按旧水位判断）",
    "季号不符": "季号不符（条目和成片不是同一季）",
    "集数不符": "集数不符（记着的集数和文件名对不上）",
    "有集数没成片": "有集数没成片（记着进度却没有路径）",
    "集表缺集": "集表缺集（水位说追到了，账本里这几集没有）",
    "同族重复": "同族重复（同一部、同一季、同一版本建了两条）",
    "名字对不上": "名字对不上（可能绑到了别的剧）",
    "每集太小": "每集太小（集数在，内容像缺段）",
    "每集太短": "每集太短（平均一集不到 45 秒，多半没并全）",
    "名字读不出集数": "名字读不出集数（解析不出起止集）",
    "时长读不出": "时长读不出（ffprobe 读不了这个文件）",
    "多重绑定": "多重绑定（多条条目指向同一个成片）",
    "输出目录不一致": "输出目录不一致",
    "成片从中途开始": "成片从中途开始（不是从第 1 集起）",
}

# 只算"硬性问题"之外的：中途开始是正常用法（有人就是从第 N 集开始追）
INFO_KINDS = {"成片从中途开始"}


def audit(cfg: dict, probe: bool = True, label: str = "") -> dict:
    """体检一份配置（不改它）。probe=False 时跳过 ffprobe，只看结构与体积。

    label 是报告上写的"这份清单来自哪里"——必须写清楚。界面上没有路径可传，
    就取当前进程真正在用的数据目录（`core.TOOL_DIR`）：源码跑是工程目录，
    装好的 exe 跑是安装目录。这两个地方的 watchlist 可能不是同一份，
    报告不写清来源，人就会拿着过期副本的结论去查现在的状态（v1.9.0 就踩了）。
    """
    items = [i for i in (cfg.get("items") or []) if isinstance(i, dict)]
    settings = cfg.get("settings") or {}
    lib_dir = Path(str(settings.get("library_dir") or "")) if settings.get("library_dir") else None
    ffprobe = ""
    if probe:
        try:
            ffprobe = str(core.ffmpeg_paths(cfg)[1] or "")
        except Exception:      # noqa: BLE001
            ffprobe = ""

    problems: list[dict] = []
    referenced: dict[str, list[str]] = defaultdict(list)
    durations: list[dict] = []
    ledgers: dict[str, list[dict]] = {}
    try:
        ledgers = episodes.load_many([str(i.get("id")) for i in items if i.get("id")])
    except Exception:      # noqa: BLE001 —— 老库没迁移时当作"没有账本"
        ledgers = {}

    def add(kind: str, item: dict, detail: str, level: str = "warn") -> None:
        problems.append({
            "kind": kind, "level": level,
            "name": item.get("name") or "",
            "season": item.get("season"),
            "have": item.get("have_upto") or 0,
            "file": item.get("merged_file") or "",
            "detail": detail,
        })

    for item in items:
        raw = str(item.get("merged_file") or "").strip()
        have = int(item.get("have_upto") or 0)
        season = int(item.get("season") or 1)

        if not raw:
            if have > 0:
                add("有集数没成片", item, f"记着本地第 {have} 集，但没有成片路径（多半是旧数据）")
            continue

        path = Path(raw)
        referenced[_norm(path)].append(str(item.get("name")))

        if not path.exists():
            add("成片失联", item, f"文件不在了：{raw}")
            continue

        parsed = core.parse_merged_file(path)
        if not parsed:
            add("名字读不出集数", item, f"文件名里没有「起-止集」：{path.name}")
            continue

        if int(parsed.get("season") or 1) != season:
            add("季号不符", item,
                f"条目是第 {season} 季，成片文件名是第 {parsed['season']} 季：{path.name}")
        if int(parsed.get("end") or 0) != have:
            add("集数不符", item,
                f"记着第 {have} 集，文件名写的是 1–{parsed['end']} 集：{path.name}")
        if int(parsed.get("start") or 1) > 1:
            add("成片从中途开始", item,
                f"文件名是 {parsed['start']}–{parsed['end']} 集，前 {parsed['start'] - 1} 集不在这个文件里",
                level="info")

        # 集级账本：水位说"到第 N 集"，账本说"1..N 里具体缺哪几集"
        rows = ledgers.get(str(item.get("id") or "")) or []
        if rows:
            lack = episodes.missing(rows, have)
            if lack:
                last = max(int(r["episode_no"]) for r in rows)
                middle = [n for n in lack if n < last]
                if middle:
                    add("集表缺集", item,
                        f"中间缺号：账本里没有第 {'、'.join(str(n) for n in middle[:12])} 集"
                        + ("…" if len(middle) > 12 else "") + f"（账本到第 {last} 集）")
                else:
                    # 缺的都在账本末集之后：多半是最后一轮合并的日志没记全，不当硬性问题
                    add("集表缺集", item,
                        f"账本只到第 {last} 集，清单记到第 {have} 集（末段日志可能没记全，"
                        f"重跑一次合并就会记上）", level="info")

        out_dir = str(item.get("output_dir") or "").strip()
        if out_dir and Path(out_dir) != path.parent:
            add("输出目录不一致", item, f"记的输出目录是 {out_dir}，成片实际在 {path.parent}")

        # 条目名和成片名差太多（剥掉季号后），说明绑错了片子
        base_file = core.strip_season(parsed.get("name") or "")
        base_item = core.strip_season(core.strip_season(item.get("name") or ""))
        if base_file and base_item and core.score_title(base_item, base_file) < 0.6:
            add("名字对不上", item,
                f"条目「{item.get('name')}」绑着「{path.name}」，剧名相似度只有 "
                f"{core.score_title(base_item, base_file):.2f}")

        # 内容体检：集数对得上不代表文件里真有那么多集
        eps = int(parsed["end"]) - int(parsed["start"]) + 1
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if eps > 0 and size:
            per_mb = size / eps / MB
            if per_mb < 3:
                add("每集太小", item,
                    f"{size / MB:.1f} MB 装 {eps} 集，平均 {per_mb:.1f} MB 一集，像缺段或只并了开头")
        if ffprobe and eps > 0:
            dur, why = verify_mod.probe_duration(path, ffprobe)
            if dur is None:
                add("时长读不出", item, why or "ffprobe 没读出时长")
            else:
                per = dur / eps
                durations.append({"name": item.get("name") or "", "file": path.name,
                                  "eps": eps, "total": dur, "per": per})
                # 只报"太短"：一集不到 45 秒基本就是缺段/没并全。
                # 反过来的"太长"没法定性——长片一集二三十分钟是正常的。
                if per < 45:
                    add("每集太短", item,
                        f"全长 {core.human_duration(dur)} / {eps} 集 = 平均 {per:.0f} 秒一集")

    # 同一份成片被多条条目引用
    for key, names in referenced.items():
        if len(names) > 1:
            problems.append({
                "kind": "多重绑定", "level": "warn",
                "name": " / ".join(names), "season": "", "have": "",
                "file": key, "detail": f"{len(names)} 条条目指向同一个成片文件",
            })

    # 版本族谱：同一部、同一季、同一版本标记却建了两条（各追一半最容易出在这）
    for conf in family_mod.conflicts(items):
        rows = conf["members"]
        problems.append({
            "kind": "同族重复", "level": "warn",
            "name": " / ".join(m["name"] for m in rows),
            "season": conf["season"], "have": " / ".join(str(m["have"]) for m in rows),
            "file": " / ".join(Path(m["file"]).name if m["file"] else "（无成片）" for m in rows),
            "detail": f"「{conf['base']}」第 {conf['season']} 季"
                      f"{('·' + conf['tag']) if conf['tag'] else ''}建了 {len(rows)} 条，"
                      f"集数各自 {('、'.join(str(m['have']) for m in rows))}；确认是一部的就删掉多余的",
        })

    # 成片库里躺着、但没有任何条目引用的文件
    # 口径是「磁盘上真实存在的视频 − 清单引用到的路径」，不能只靠 scan_library 的解析结果：
    # 它只认「剧名+起止集」这种名字，名字里没集数、或改名成别的名字的文件会被整条漏掉
    # （实测：F:\girls 下 2 个没人认领的大视频，旧口径只报出 1 个）。
    orphans: list[str] = []
    if lib_dir and lib_dir.is_dir():
        parsed: dict[str, dict] = {}
        try:
            parsed = {_norm(r["path"]): r for r in core.scan_library(lib_dir)}
        except Exception:      # noqa: BLE001 —— 解析不出来也要把"没人认领"说出来
            parsed = {}
        for p in _iter_videos(lib_dir):
            if _norm(p) in referenced:
                continue
            row = parsed.get(_norm(p))
            if row:
                orphans.append(f"{p.name}（{row['start']}–{row['end']} 集，第 {row['season']} 季）")
            else:
                orphans.append(f"{p.name}（在 {p.parent.name} 下，文件名里读不出集数）")

    # 集级账本的覆盖情况（不是问题，只是"这条账本有多可信"的说明）
    ledger_built = sum(1 for key in ledgers if ledgers.get(key))
    ledger_verified = sum(1 for key, rows in ledgers.items()
                          if rows and all(int(r.get("verified") or 0) for r in rows))
    ledger_missing = sum(1 for p in problems if p["kind"] == "集表缺集")

    # 版本族谱的规模（同样是说明，不是问题）
    families = family_mod.build(items)
    multi = [f for f in families if len(f["members"]) > 1]
    family_stats = {
        "keys": len(families),
        "multi": len(multi),
        "largest": max((len(f["members"]) for f in families), default=0),
        "largest_base": multi[0]["base"] if multi else "",
    }

    return {
        "root": str(label or core.TOOL_DIR),
        "family": family_stats,
        "ledger": {"built": ledger_built, "verified": ledger_verified,
                   "missing": ledger_missing, "items": len(items)},
        "generated": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
        "probed": bool(ffprobe),
        "total": len(items),
        "with_file": sum(1 for i in items if str(i.get("merged_file") or "").strip()),
        "enabled": sum(1 for i in items if i.get("enabled")),
        "problems": problems,
        "orphans": orphans,
        "library_dir": str(lib_dir or ""),
        "durations": durations,
    }


def summary_text(res: dict) -> str:
    """一行结论，界面上先看这个。"""
    hard = sum(1 for p in res["problems"] if p.get("level") != "info")
    soft = len(res["problems"]) - hard
    parts = [f"体检了 {res['total']} 条：硬性问题 {hard} 处"]
    if soft:
        parts.append(f"提示 {soft} 处")
    if res["orphans"]:
        parts.append(f"没人认领的成片 {len(res['orphans'])} 个")
    ledger = res.get("ledger") or {}
    if ledger.get("missing"):
        parts.append(f"账本缺集 {ledger['missing']} 条")
    dupes = sum(1 for p in res["problems"] if p["kind"] == "同族重复")
    if dupes:
        parts.append(f"同族重复 {dupes} 条")
    if not hard and not soft and not res["orphans"]:
        parts.append("清单和磁盘对得上")
    return "，".join(parts)


def _ledger_line(res: dict) -> str:
    ledger = res.get("ledger") or {}
    built = int(ledger.get("built") or 0)
    total = int(ledger.get("items") or 0)
    if not total:
        return ""
    if not built:
        return f"集级账本：{total} 条都还没有（跑一轮追更或从日志回填后就能定位缺集）"
    return (f"集级账本：{built}/{total} 条已建，其中 {int(ledger.get('verified') or 0)} 条每集都精确；"
            f"其余是按集数均分 / 从日志回溯的估算")


def _family_line(res: dict) -> str:
    fam = res.get("family") or {}
    keys = int(fam.get("keys") or 0)
    if not keys:
        return ""
    multi = int(fam.get("multi") or 0)
    if not multi:
        return f"版本族谱：{keys} 个基名，两条以上同基名的情况没有（每个基名只有一条）"
    return (f"版本族谱：{keys} 个基名，其中 {multi} 个含多个版本/季"
            f"（最多 {fam.get('largest')} 条：『{fam.get('largest_base')}』）")


def render(res: dict) -> str:
    kinds: dict[str, list[dict]] = defaultdict(list)
    for p in res["problems"]:
        kinds[p["kind"]].append(p)

    lines = [
        "# 追更库体检报告",
        "",
        f"- 数据目录：`{res['root'] or '（当前运行的数据目录）'}`",
        f"- 生成时间：{res['generated']}",
        f"- 清单条目：{res['total']} 条（启用 {res['enabled']}），其中 {res['with_file']} 条记着成片路径",
        f"- 成片库目录：`{res['library_dir']}`" if res["library_dir"] else "- 成片库目录：未设置",
        f"- 时长体检：{'已逐条读时长' if res['probed'] else '跳过（--no-probe）'}",
        *([f"- {line}" for line in [_ledger_line(res), _family_line(res)] if line]),
        "",
        "## 结论",
        "",
    ]

    hard = sum(1 for p in res["problems"] if p.get("level") != "info")
    if not res["problems"] and not res["orphans"]:
        lines.append("清单和磁盘对得上，没有发现失配。")
    else:
        tail = f"，另有 {len(res['orphans'])} 个成片没有被任何条目引用" if res["orphans"] else ""
        lines.append(f"发现 **{len(res['problems'])}** 处需要留意（其中硬性问题 {hard} 处）{tail}。")
    lines.append("")

    for kind in ORDER:
        rows = kinds.get(kind) or []
        if not rows:
            continue
        lines.append(f"### {TITLES.get(kind, kind)} · {len(rows)} 条")
        lines.append("")
        lines.append("| 条目 | 记着 | 文件 | 说明 |")
        lines.append("|---|---|---|---|")
        for r in rows:
            have = f"第 {r['have']} 集" if r["have"] not in ("", None) else "—"
            fname = Path(r["file"]).name if r["file"] else "—"
            lines.append(f"| {r['name']} | {have} | {fname} | {r['detail']} |")
        lines.append("")

    if res["orphans"]:
        lines.append(f"### 成片库里没被引用的成片 · {len(res['orphans'])} 个")
        lines.append("")
        lines.append("这些文件在成片库里，但清单里没有任何条目指向它们（可能是改过名、或删了条目留下的）。")
        lines.append("")
        for o in res["orphans"]:
            lines.append(f"- {o}")
        lines.append("")

    if res.get("durations"):
        rows = res["durations"]
        pers = sorted(r["per"] for r in rows)
        med = pers[len(pers) // 2]
        lines.append(f"### 每集时长参考 · {len(rows)} 个成片读完")
        lines.append("")
        lines.append(f"每集中位数 {med:.0f} 秒（{med / 60:.1f} 分钟）。这里只作参照，不判问题——"
                     "长片一集二三十分钟也正常。")
        lines.append("")
        lines.append("| 条目 | 集数 | 全长 | 每集平均 |")
        lines.append("|---|---|---|---|")
        for r in sorted(rows, key=lambda x: x["per"])[:5]:
            lines.append(f"| {r['name']}（最短） | {r['eps']} | "
                         f"{core.human_duration(r['total'])} | {r['per']:.0f} 秒 |")
        for r in sorted(rows, key=lambda x: -x["per"])[:3]:
            lines.append(f"| {r['name']}（最长） | {r['eps']} | "
                         f"{core.human_duration(r['total'])} | {r['per']:.0f} 秒 |")
        lines.append("")

    lines.append("## 说明")
    lines.append("")
    lines.append("- 本报告只读：没有改清单、没有动视频、没有写索引库。")
    lines.append("- 上面的「数据目录」是这份清单所在的位置：源码运行读工程目录，装好的程序读安装目录，"
                 "两边可能不是同一份清单。对不上时先确认你看的是哪一份。")
    lines.append("- 修复动作都还没做；要先看这份清单确认哪些是真问题，再决定自动修还是逐条处理。")
    lines.append("")
    return "\n".join(lines)
