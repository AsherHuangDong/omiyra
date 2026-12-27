# -*- coding: utf-8 -*-
"""库体检（只读）：把追更清单的「记着的集数」跟磁盘上的成片挨条对一遍。

为什么要有这个：清单里存的是 `have_upto=15` 这种单一水位，它只说明"追到第 15 集"，
并不说明「1–15 集都在同一个文件里」「那个文件还在那个位置」「文件名和条目是同一季」。
v1.8.7 修的季号错绑就是其中一种；这里把所有同族的失配一次性列出来。

用法：
    python tools\\audit_library.py                 # 体检已安装的那份数据
    python tools\\audit_library.py --root <目录>    # 体检指定数据目录
    python tools\\audit_library.py --out 报告.md    # 指定输出
只读：不改清单、不动视频、不写库。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core  # noqa: E402
from engine import verify as verify_mod  # noqa: E402

DEFAULT_ROOT = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OMIYRA"
MB = 1024 * 1024


def load_cfg(root: Path) -> dict:
    cfg_file = root / "watchlist.json"
    if not cfg_file.exists():
        raise SystemExit(f"找不到清单：{cfg_file}")
    return json.loads(cfg_file.read_text(encoding="utf-8"))


def audit(root: Path, probe: bool = True) -> dict:
    cfg = load_cfg(root)
    items = [i for i in (cfg.get("items") or []) if isinstance(i, dict)]
    settings = cfg.get("settings") or {}
    lib_dir = Path(str(settings.get("library_dir") or "")) if settings.get("library_dir") else None
    ffprobe = ""
    if probe:
        try:
            ffprobe = str((core.ffmpeg_paths(cfg)[1] or ""))
        except Exception:      # noqa: BLE001
            ffprobe = ""

    problems: list[dict] = []
    referenced: dict[str, list[str]] = defaultdict(list)
    durations: list[dict] = []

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
        referenced[str(path).lower()].append(str(item.get("name")))

        if not path.exists():
            add("成片失联", item, f"文件不在了：{raw}")
            continue

        parsed = core.parse_merged_file(path)
        if not parsed:
            add("名字读不出集数", item, f"文件名里没有「起-止集」：{path.name}")
            continue

        if int(parsed.get("season") or 1) != season:
            add("季号不符", item, f"条目是第 {season} 季，成片文件名是第 {parsed['season']} 季：{path.name}")
        if int(parsed.get("end") or 0) != have:
            add("集数不符", item,
                f"记着第 {have} 集，文件名写的是 1–{parsed['end']} 集：{path.name}")
        if int(parsed.get("start") or 1) > 1:
            add("成片从中途开始", item,
                f"文件名是 {parsed['start']}–{parsed['end']} 集，前 {parsed['start'] - 1} 集不在这个文件里",
                level="info")

        out_dir = str(item.get("output_dir") or "").strip()
        if out_dir and Path(out_dir) != path.parent:
            add("输出目录不一致", item,
                f"记的输出目录是 {out_dir}，成片实际在 {path.parent}")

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
            per = size / eps / MB
            if per < 3:
                add("每集太小", item,
                    f"{size / MB:.1f} MB 装 {eps} 集，平均 {per:.1f} MB 一集，像缺段或只并了开头")
        if ffprobe and eps > 0:
            dur, why = verify_mod.probe_duration(path, ffprobe)
            if dur is None:
                add("时长读不出", item, why or "ffprobe 没读出时长")
            else:
                per = dur / eps
                durations.append({"name": item.get("name") or "", "file": path.name,
                                  "eps": eps, "total": dur, "per": per})
                # 只报"太短"：一集不到 45 秒，基本就是缺段/没并全，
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

    # 成片库里躺着、但没有任何条目引用的文件
    orphans: list[str] = []
    if lib_dir and lib_dir.is_dir():
        for row in core.scan_library(lib_dir):
            p = Path(row["path"])
            if str(p).lower() not in referenced:
                orphans.append(f"{p.name}（{row['start']}–{row['end']} 集，第 {row['season']} 季）")

    return {
        "root": str(root),
        "total": len(items),
        "with_file": sum(1 for i in items if str(i.get("merged_file") or "").strip()),
        "enabled": sum(1 for i in items if i.get("enabled")),
        "problems": problems,
        "orphans": orphans,
        "library_dir": str(lib_dir or ""),
        "durations": durations,
    }


def render(res: dict) -> str:
    kinds: dict[str, list[dict]] = defaultdict(list)
    for p in res["problems"]:
        kinds[p["kind"]].append(p)

    lines = [
        "# 追更库体检报告",
        "",
        f"- 数据目录：`{res['root']}`",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- 清单条目：{res['total']} 条（启用 {res['enabled']}），其中 {res['with_file']} 条记着成片路径",
        f"- 成片库目录：`{res['library_dir']}`" if res["library_dir"] else "- 成片库目录：未设置",
        "",
        "## 结论",
        "",
    ]

    hard = sum(len(v) for k, v in kinds.items() if k not in {"成片从中途开始"})
    if not res["problems"] and not res["orphans"]:
        lines.append("清单和磁盘对得上，没有发现失配。")
    else:
        tail = f"，另有 {len(res['orphans'])} 个成片没有被任何条目引用" if res["orphans"] else ""
        lines.append(f"发现 **{len(res['problems'])}** 处需要留意（其中硬性问题 {hard} 处）{tail}。")
    lines.append("")

    order = ["成片失联", "季号不符", "集数不符", "有集数没成片", "名字对不上",
             "每集太小", "每集太短", "名字读不出集数", "时长读不出",
             "多重绑定", "输出目录不一致", "成片从中途开始"]
    titles = {
        "成片失联": "成片失联（文件不在了，追更仍按旧水位判断）",
        "季号不符": "季号不符（条目和成片不是同一季）",
        "集数不符": "集数不符（记着的集数和文件名对不上）",
        "有集数没成片": "有集数没成片（记着进度却没有路径）",
        "名字对不上": "名字对不上（可能绑到了别的剧）",
        "每集太小": "每集太小（集数在，内容像缺段）",
        "每集太短": "每集太短（平均一集不到 45 秒，多半没并全）",
        "名字读不出集数": "名字读不出集数（解析不出起止集）",
        "时长读不出": "时长读不出（ffprobe 读不了这个文件）",
        "多重绑定": "多重绑定（多条条目指向同一个成片）",
        "输出目录不一致": "输出目录不一致",
        "成片从中途开始": "成片从中途开始（不是从第 1 集起）",
    }
    for kind in order:
        rows = kinds.get(kind) or []
        if not rows:
            continue
        lines.append(f"### {titles.get(kind, kind)} · {len(rows)} 条")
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
                     f"长片一集二三十分钟也正常。")
        lines.append("")
        lines.append("| 条目 | 集数 | 全长 | 每集平均 |")
        lines.append("|---|---|---|---|")
        for r in sorted(rows, key=lambda x: x["per"])[:5]:
            lines.append(f"| {r['name']}（最短） | {r['eps']} | {core.human_duration(r['total'])} | {r['per']:.0f} 秒 |")
        for r in sorted(rows, key=lambda x: -x["per"])[:3]:
            lines.append(f"| {r['name']}（最长） | {r['eps']} | {core.human_duration(r['total'])} | {r['per']:.0f} 秒 |")
        lines.append("")

    lines.append("## 说明")
    lines.append("")
    lines.append("- 本报告只读：没有改清单、没有动视频、没有写索引库。")
    lines.append("- 修复动作都还没做；要先看这份清单确认哪些是真问题，再决定自动修还是逐条处理。")
    lines.append("")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="追更库体检（只读）")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="数据目录（默认是已安装的那份）")
    ap.add_argument("--out", default="", help="报告输出路径（默认 tools/library-audit-日期.md）")
    ap.add_argument("--no-probe", action="store_true", help="跳过 ffprobe 时长体检（快，但看不出缺段）")
    args = ap.parse_args(argv)

    root = Path(args.root)
    res = audit(root, probe=not args.no_probe)
    text = render(res)
    out = Path(args.out) if args.out else (ROOT / "tools" / f"library-audit-{datetime.now():%Y%m%d-%H%M}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n报告已写入：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
