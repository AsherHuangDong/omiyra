# -*- coding: utf-8 -*-
"""库体检工具的自测：人造一份"各种都错"的清单，看它能不能全报出来。

这个测试的意义：真实数据跑出「0 处失配」时，必须能证明是数据真干净，
而不是脚本根本没在检查。所以这里每种问题都造一条。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import audit as audit_mod  # noqa: E402

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    lib = base / "库"
    lib.mkdir()

    s1 = lib / "测试剧1-15.mp4"
    s1.write_bytes(b"x")
    s2 = lib / "另一部1-12.mp4"
    s2.write_bytes(b"x")
    mid = lib / "中途的剧5-15.mp4"
    mid.write_bytes(b"x")
    multi = lib / "共用的剧1-3.mp4"
    multi.write_bytes(b"x")
    tiny = lib / "小文件剧1-10.mp4"
    tiny.write_bytes(b"x" * (1 * 1024 * 1024))        # 1 MB 装 10 集
    orphan = lib / "没人认领的剧1-1.mp4"
    orphan.write_bytes(b"x")

    items = [
        # 正常的一条（不该被报）
        {"name": "测试剧", "season": 1, "have_upto": 15, "merged_file": str(s1),
         "output_dir": str(lib)},
        # 1 成片失联
        {"name": "丢了的剧", "season": 1, "have_upto": 6,
         "merged_file": str(lib / "丢了的剧1-6.mp4")},
        # 2 季号不符：第 2 季条目绑第 1 季文件
        {"name": "另一部第二季", "season": 2, "have_upto": 12, "merged_file": str(s2),
         "output_dir": str(lib)},
        # 3 集数不符：记 9 集，文件是 1-12
        {"name": "另一部", "season": 1, "have_upto": 9, "merged_file": str(s2),
         "output_dir": str(lib)},
        # 4 有集数没成片
        {"name": "空壳的剧", "season": 1, "have_upto": 5, "merged_file": ""},
        # 5 名字对不上
        {"name": "完全不相关的剧", "season": 1, "have_upto": 15, "merged_file": str(s1),
         "output_dir": str(lib)},
        # 6 多重绑定（与"测试剧"共用 s1）——上面这条已经占了第二个引用
        # 7 中途开始
        {"name": "中途的剧", "season": 1, "have_upto": 15, "merged_file": str(mid),
         "output_dir": str(lib)},
        # 8 每集太小
        {"name": "小文件剧", "season": 1, "have_upto": 10, "merged_file": str(tiny),
         "output_dir": str(lib)},
        # 9 输出目录不一致
        {"name": "共用的剧", "season": 1, "have_upto": 3, "merged_file": str(multi),
         "output_dir": str(base / "别处")},
        # 10 名字读不出集数
        {"name": "没集数的剧", "season": 1, "have_upto": 2,
         "merged_file": "", "output_dir": ""},
    ]
    items.append({"name": "名字怪怪的剧", "season": 1, "have_upto": 2,
                  "merged_file": str(lib / "终极版.mp4")})
    (lib / "终极版.mp4").write_bytes(b"x")

    cfg = {"settings": {"library_dir": str(lib)}, "items": items}
    (base / "watchlist.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    res = audit_mod.audit(cfg, probe=False, label=str(base))
    kinds = {}
    for p in res["problems"]:
        kinds.setdefault(p["kind"], []).append(p)

    print("[1] 每种失配都要报出来")
    for kind in ("成片失联", "季号不符", "集数不符", "有集数没成片", "名字对不上",
                 "多重绑定", "成片从中途开始", "每集太小", "输出目录不一致",
                 "名字读不出集数"):
        check(f"报出「{kind}」", kind in kinds, f"实际报了：{sorted(kinds)}")

    print("[2] 正常的条目不能被误报")
    normal = [p for p in res["problems"]
              if p["kind"] in ("季号不符", "集数不符", "名字对不上") and p["name"] == "测试剧"]
    check("正常条目（第 1 季、1-15、同名）没被报", not normal, str(normal))

    print("[3] 孤儿成片")


    orphans = " ".join(res["orphans"])
    check("库里有、清单没引用的文件被列出", "没人认领的剧1-1.mp4" in orphans, orphans)
    check("被引用的文件不算孤儿", "测试剧1-15.mp4" not in orphans, orphans)

    print("[4] 报告能渲染")
    text = audit_mod.render(res)
    check("结论里给出问题数", "处需要留意" in text)
    check("每类都有小标题", "### 季号不符" in text)
    check("写明只读", "没有改清单" in text)

    print("[5] 一行结论（界面用）")
    line = audit_mod.summary_text(res)
    check("结论里带条数与硬性问题数", "体检了 11 条" in line and "硬性问题" in line, line)
    check("提示项单独计数、不混进硬性", "提示" in line, line)
    check("列出没人认领的成片数", "没人认领的成片 1 个" in line, line)

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
