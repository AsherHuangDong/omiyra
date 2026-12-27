"""季号绑定：旧成片只认同季，错绑要能断开，全程离线。

跑法：
    python tests\test_season_bind.py

三个真实场景（用户实测）：
1. 本地第 1 季到 15 集，第 2 季源上只有 12 集。给第 2 季点「接着往后续集」时，
   旧成片认错成第 1 季的 15 集 → 永远「已最新」，第二季一集都下不来。
2. 已经错绑进清单的条目，启动要能自动断开（本地归 0）。
3. 同季的（「…第二季1-8.mp4」配「…第二季」条目）不能被误断。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import updater_core as core  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail="") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


TMP = Path(tempfile.mkdtemp(prefix="vu_season_"))
LIB = TMP / "成片库"
LIB.mkdir(parents=True, exist_ok=True)
S1 = LIB / "韵母攻略2048版1-15.mp4"
S2 = LIB / "韵母攻略第二季1-8.mp4"
for p in (S1, S2):
    p.write_bytes(b"")      # 名字才是重点，内容不必是真视频

CFG = {"settings": {"library_dir": str(LIB)}, "items": []}

print("[1] 旧成片只认同季")
# 只有第 1 季成片时的真实场景（用户这台机器的情况）
ONLY_S1 = TMP / "只有第一季"
ONLY_S1.mkdir(parents=True, exist_ok=True)
(ONLY_S1 / "韵母攻略2048版1-15.mp4").write_bytes(b"")
cfg_s1 = {"settings": {"library_dir": str(ONLY_S1)}, "items": []}
none_hit = core.find_local_movie("韵母攻略2048版第二季", cfg_s1)
check("成片库只有第 1 季 15 集时，第 2 季不认领", none_hit is None,
      f"误认成 {none_hit['name'] if none_hit else '-'}")
hit2 = core.find_local_movie("韵母攻略2048版第二季", CFG)
check("第 2 季不会认第 1 季那条 15 集", not (hit2 and hit2["path"] == str(S1)),
      f"{hit2['name'] if hit2 else '-'}")
hit1 = core.find_local_movie("韵母攻略2048版", CFG)
check("第 1 季认得第 1 季成片", hit1 is not None and hit1["end"] == 15,
      f"{hit1['name'] if hit1 else '-'} 到第 {hit1['end'] if hit1 else 0} 集")
hit_s2 = core.find_local_movie("韵母攻略第二季", CFG)
check("第 2 季认得第 2 季成片", hit_s2 is not None and hit_s2["end"] == 8,
      f"{hit_s2['name'] if hit_s2 else '-'}")

print("[2] 已错绑的条目要能断开")
cfg = {"settings": {"library_dir": str(LIB)}, "items": [
    {"id": "bad", "name": "韵母攻略2048第二季", "season": 2, "have_upto": 15,
     "merged_file": str(S1), "output_dir": str(LIB), "enable": True},
    {"id": "good", "name": "韵母攻略第二季", "season": 2, "have_upto": 8,
     "merged_file": str(S2), "output_dir": str(LIB)},
    {"id": "empty", "name": "别的剧", "season": 2, "have_upto": 0, "merged_file": ""},
]}
fixed = core.detach_wrong_season_items(cfg)
bad, good, empty = cfg["items"]
check("错绑的第 2 季条目被断开", [i["id"] for i in fixed] == ["bad"],
      [i["id"] for i in fixed])
check("断开后本地集数归零、路径清空",
      bad["have_upto"] == 0 and bad["merged_file"] == "" and bad["output_dir"] == "",
      f"have={bad['have_upto']} merged={bad['merged_file']!r}")
check("断开时留一句人话说明", "第 1 季" in bad["note"] and "第 2 季" in bad["note"],
      bad["note"])
check("同季的正确条目不动", good["merged_file"] == str(S2) and good["have_upto"] == 8,
      f"{good['merged_file']}")
check("本来没绑成片的条目不动", empty["merged_file"] == "" and not empty.get("note"))

print("[3] 用户把条目季号改成第 1 季后，原来那条第 2 季成片也要断开")
cfg2 = {"settings": {"library_dir": str(LIB)}, "items": [
    {"id": "changed", "name": "韵母攻略第二季", "season": 1, "have_upto": 8,
     "merged_file": str(S2), "output_dir": str(LIB)},
]}
fixed2 = core.detach_wrong_season_items(cfg2)
check("改季号后断开", len(fixed2) == 1 and cfg2["items"][0]["have_upto"] == 0,
      f"fixed={len(fixed2)} have={cfg2['items'][0]['have_upto']}")

print("[4] 再跑一次不该重复断开")
again = core.detach_wrong_season_items(cfg)
check("断开过的不会被反复记一遍", again == [], [i["id"] for i in again])

print()
ok = sum(1 for _, c, _ in RESULTS if c)
print(f"{ok}/{len(RESULTS)} 项通过")
if ok != len(RESULTS):
    print("失败：" + "；".join(n for n, c, _ in RESULTS if not c))
    sys.exit(1)
