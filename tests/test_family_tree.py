# -*- coding: utf-8 -*-
"""版本族谱（v1.11）自测：基名/版本标记/季的切分、族聚合、同族重复、体检接入。

这个测试的意义：族谱决定「哪几条是同一部的不同版本」，切错一个字就会把
「韵母攻略2048版」和「韵母攻略黄果版」当成同一部（或反过来把同一部拆成两族）。
所以每种写法各造一遍，并把「不该提示相近」的回归也钉住。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core          # noqa: E402
from engine import family            # noqa: E402
from engine import audit as audit_mod  # noqa: E402

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


# --- 1. 名字切分 ------------------------------------------------------------
cases = {
    "韵母攻略2048版": ("韵母攻略", "2048版"),
    "韵母攻略2048版第二季": ("韵母攻略", "2048版"),
    "韵母攻略黄果版": ("韵母攻略", "黄果版"),
    "人妻猎人51版": ("人妻猎人", "51版"),
    "一个很长的剧名（黄果版）": ("一个很长的剧名", "黄果版"),
    "母姐攻略完整版": ("母姐攻略", ""),      # 画质/剪辑修饰不算另一版
    "母姐攻略": ("母姐攻略", ""),
    "花魁版": ("花魁版", ""),                # 只剩两个字，拆出来基名就没了 → 不拆
    "黄金男孩：我和六个美女的绅士游戏-下篇": ("黄金男孩：我和六个美女的绅士游戏-下篇", ""),
}
for name, (want_base, want_tag) in cases.items():
    got_base, got_tag = core.split_title_tag(name)
    check(f"切分 {name}", (got_base, got_tag) == (want_base, want_tag), f"{got_base!r},{got_tag!r}")

check("季号 第二季 → 2", core.season_from_name("韵母攻略2048版第二季") == 2)
check("没写季 → 0（调用方补 1）", core.season_from_name("母姐攻略") == 0)

# --- 2. parts / 基名 --------------------------------------------------------
p = family.parts("韵母攻略2048版第二季")
check("parts 基名", p["base_key"] == core.normalize_title("韵母攻略"), str(p))
check("parts 版本标记", p["tag"] == "2048版", str(p))
check("parts 季", p["season"] == 2, str(p))
check("parts 无标记", family.parts("母姐攻略")["tag"] == "")

# --- 3. build：族聚合与排序 ------------------------------------------------
items = [
    {"id": "a", "name": "韵母攻略2048版", "have_upto": 15, "merged_file": "F:/g/a.mp4", "enabled": True},
    {"id": "b", "name": "韵母攻略2048版第二季", "have_upto": 12, "merged_file": "F:/g/b.mp4", "enabled": True},
    {"id": "c", "name": "韵母攻略黄果版", "have_upto": 9, "merged_file": "F:/g/c.mp4", "enabled": True},
    {"id": "d", "name": "母姐攻略", "have_upto": 13, "merged_file": "F:/g/d.mp4", "enabled": True},
    {"id": "e", "name": "完全无关的剧名", "have_upto": 3, "merged_file": "F:/g/e.mp4", "enabled": True},
]
fams = family.build(items)
big = next(f for f in fams if f["base_key"] == core.normalize_title("韵母攻略"))
check("三条同族", len(big["members"]) == 3, str([m["name"] for m in big["members"]]))
check("族内按季排序（第 1 季在前）", [m["season"] for m in big["members"]] == [1, 1, 2],
      str([m["season"] for m in big["members"]]))
check("季清单", big["seasons"] == [1, 2], str(big["seasons"]))
check("版本清单", big["tags"] == ["2048版", "黄果版"], str(big["tags"]))
check("成员多的族排前面", fams[0]["base_key"] == big["base_key"], str([f["base"] for f in fams]))
check("单条也成族", any(len(f["members"]) == 1 and f["base"] == "母姐攻略" for f in fams))

fam = family.family_of(items, "b")
check("family_of 找得到", fam is not None and len(fam["members"]) == 3, str(fam))
desc = family.describe(items, items[1])
check("describe 带版本/季/同族数", "2048版" in desc and "第 2 季" in desc and "同族 3 条" in desc, desc)

# --- 4. conflicts：同族同季同版两条 ----------------------------------------
dup = [
    {"id": "x", "name": "母姐攻略", "season": 1, "have_upto": 13,
     "merged_file": "F:/g/x1-13.mp4", "enabled": True},
    {"id": "y", "name": "母姐攻略", "season": 1, "have_upto": 7,
     "merged_file": "F:/g/y1-7.mp4", "enabled": True},
]
con = family.conflicts(dup)
check("同族同季同版两条 → 冲突", len(con) == 1 and len(con[0]["members"]) == 2, str(con))

same_file = [dict(dup[0]), dict(dup[1], merged_file="F:/g/x1-13.mp4")]
check("指向同一个成片 → 不算冲突", family.conflicts(same_file) == [], str(family.conflicts(same_file)))

disabled = [dict(dup[0]), dict(dup[1], enabled=False)]
check("其中一条停用 → 不算冲突", family.conflicts(disabled) == [], str(family.conflicts(disabled)))

diff_tag = [dict(dup[0]), dict(dup[1], name="母姐攻略黄果版")]
check("不同版本 → 不算冲突", family.conflicts(diff_tag) == [], str(family.conflicts(diff_tag)))

# --- 5. 相近提示：不同版不提示，写错字仍提示 -------------------------------
cfg = {"items": items}
near, score = core.find_similar_item(cfg, "韵母攻略黄果版")
check("另一版不提示相近", near is None, str((near, score)))
near, score = core.find_similar_item(cfg, "母姐攻掠")
check("写错一个字仍提示相近", near is not None and near["id"] == "d" and score >= 0.75,
      str((near, score)))
near, score = core.find_similar_item(cfg, "母姐攻略完整版")
check("完整版归同一版（不提示为相近）", near is None, str((near, score)))
same, _ = core.find_same_item(cfg, "韵母攻略2048版第二季")
check("同版同季判同一条", same is not None and same["id"] == "b", str(same))
same, _ = core.find_same_item(cfg, "韵母攻略2048版")
check("同版不同季不是同一条", same is None or same["id"] != "b", str(same))

# --- 6. 体检接入 ----------------------------------------------------------
ares = audit_mod.audit({"items": dup, "settings": {}}, probe=False, label="测试库")
kinds = [p["kind"] for p in ares["problems"]]
check("体检报出同族重复", "同族重复" in kinds, str(kinds))
check("同族重复算硬性（不是 info）",
      any(p["kind"] == "同族重复" and p.get("level") != "info" for p in ares["problems"]),
      str([(p["kind"], p.get("level")) for p in ares["problems"]]))
st = audit_mod.summary_text(ares)
check("结论行写出同族重复条数", "同族重复 1 条" in st, st)
rep = audit_mod.render(ares)
check("报告里有版本族谱一行", "版本族谱：" in rep, rep[:400])
check("族谱统计算对了", ares["family"]["keys"] == 1 and ares["family"]["largest"] == 2,
      str(ares.get("family")))

# --- 7. 真实清单不炸 ------------------------------------------------------
real = core.load_config() if hasattr(core, "load_config") else {}
if real.get("items"):
    fams = family.build(real["items"])
    con = family.conflicts(real["items"])
    print(f"      真实清单：{len(real['items'])} 条 → {len(fams)} 个基名，"
          f"{sum(1 for f in fams if len(f['members']) > 1)} 个多版本族，{len(con)} 处同族重复")
    check("真实清单能建族谱", len(fams) >= 1, str(len(fams)))

print()
if fails:
    print(f"{len(fails)} 项失败：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
