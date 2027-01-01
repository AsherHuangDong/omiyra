# -*- coding: utf-8 -*-
"""P1（v1.15.13）：集号冲突挂「待人工」+ 缺集清单与统一搜索同源。

两条体验规矩：
 a 集号冲突挂起——同一条视频能读出两套集号（正文区间 vs 文件名），数字对不上、
   文件名里又写着这部剧（按标题也判不出谁的），就**不许猜**：不进集表 → 不下载 →
   原成片一个字节不动，只挂一条「待人工」。
 b 缺集清单常驻可见，且**只有一处口径**（`tg_missing_list` / `CheckResult.missing` /
   `TG_COVERAGE`），界面读它，不再按水位另算一遍。

跑法：`py -3.12 tests\\test_v11513_p1_pending_missing.py`
退出码：全过 0，任一项失败 1。
"""
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import updater_core as core  # noqa: E402

fail = 0
total = 0


def check(name, cond, extra=""):
    global fail, total
    total += 1
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f" | {extra}"))
    if not cond:
        fail += 1


# ---------------------------------------------------------------- a 两套读法
r = core._tg_ep_readings("《双生》第5集", "双生第6集.mp4", 0, ("双生",))
check("a 两套读数不一致 + 文件名带剧名 → 判冲突",
      r["conflict"] is True and r["text"] == 5 and r["file"] == 6, r)

r = core._tg_ep_readings("《双生》第5集", "双生第5集.mp4", 0, ("双生",))
check("a 两套读数一致 → 不冲突", r["conflict"] is False and r["file"] == 5, r)

r = core._tg_ep_readings("《双生》第5集", "12月23日 (4)(22).mp4", 0, ("双生",))
check("a 文件名只是批次号（不带剧名）→ 不冲突，仍按正文（老行为不变）",
      r["conflict"] is False and r["text"] == 5 and r["file"] == 22, r)

r = core._tg_ep_readings("《双生》EP1-3", "双生第2集.mp4", 1, ("双生",))
check("a 相册第 i 个按 start+i 对集（EP1-3 的第 2 个 → 第 2 集，与文件名一致）",
      r["conflict"] is False and r["text"] == 2 and r["file"] == 2, r)


def hit(text, files, hid=100):
    return {"id": hid, "chatId": 1, "chatTitle": "某频道",
            "text": text,
            "album": [{"id": hid * 10 + i, "kind": "document", "ext": "mp4",
                       "file": f, "size": 10_000_000, "duration": 600}
                      for i, f in enumerate(files)]}


groups = core._tg_group_hits([hit("《双生》第5集", ["双生第6集.mp4"])], "双生")
g = list(groups.values())[0]
check("a 冲突那条不进集表（所以不会被下载）", g["eps"] == {}, sorted(g["eps"]))
check("a 但留了一条待人工记录，且写明两套读数",
      len(g.get("pending") or []) == 1
      and g["pending"][0]["ep_text"] == 5 and g["pending"][0]["ep_file"] == 6,
      g.get("pending"))

groups = core._tg_group_hits(
    [hit("《双生》第5集", ["双生第6集.mp4"]), hit("《双生》第6集", ["双生第6集.mp4"], hid=200)],
    "双生")
g = list(groups.values())[0]
check("a 同一组里「正常那条」照旧入表，冲突那条只挂待人工",
      sorted(g["eps"]) == [6] and len(g.get("pending") or []) == 1,
      f"eps={sorted(g['eps'])} pending={len(g.get('pending') or [])}")

pend: list = []
eps, title_hit = core._tg_parse_hits([hit("《双生》第5集", ["双生第6集.mp4"])], "双生",
                                    pending_out=pend)
check("a _tg_parse_hits 把待人工往外传（给了 pending_out 才能拿到）",
      eps == {} and len(pend) == 1 and pend[0]["file"] == "双生第6集.mp4", (eps, pend))
eps2, _ = core._tg_parse_hits([hit("《双生》第5集", ["双生第6集.mp4"])], "双生")
check("a 老调用（不传 pending_out）签名不变，仍返回两元组", isinstance(eps2, dict), eps2)

# ---------------------------------------------------------------- b 缺集清单
check("b tg_missing_list([1,2,4,7], 7) == [3,5,6]",
      core.tg_missing_list([1, 2, 4, 7], 7) == [3, 5, 6])
check("b 水位 0 时不报缺（还没追过）", core.tg_missing_list([], 0) == [])


def chan(title, eps, pending=None):
    return {"chat": "t.me/x", "chat_id": 1, "title": title,
            "eps": {e: {"id": 1000 + e, "file": f"双生第{e}集.mp4", "ep": e,
                        "exact": True, "dur": 600, "size": 1} for e in eps},
            "hit_title": title, "score": 0.95, "pending": pending or []}


item = {"id": "T1", "name": "双生", "have_upto": 2}
pend_rec = {"title": "双生", "file": "双生第9集.mp4", "msg_id": 99,
            "ep_text": 8, "ep_file": 9, "why": "两套读数不一致"}
res = core._check_telegram_multi(item, {"settings": {}}, lambda *_: None,
                                 [chan("双生", [1, 2, 4, 7], [pend_rec])], "双生")
check("b CheckResult.missing 就是 1..latest 的缺口", res.missing == [3, 5, 6], res.missing)
check("b 待人工随检查结果带出（含两套读数与文件名）",
      len(res.pending_manual) == 1 and res.pending_manual[0]["ep_file"] == 9,
      res.pending_manual)
check("b note 里写明缺集清单（用户看日志也能看到同一批数字）",
      "缺集清单" in res.note and "第 3、5、6 集" in res.note, res.note)
check("b note 里写明待人工，并说明原成片未动",
      "待人工" in res.note and "原成片不动" in res.note, res.note)
check("b 待人工那集不进 new_messages（不下载 → 原成片不动）",
      {int(m["ep"]) for m in res.new_messages} == {4, 7},
      [(m.get("ep"), m.get("file")) for m in res.new_messages])
cov = core.tg_coverage_of(item)
check("b 覆盖情况按条目缓存，界面能随时读回（常驻可见）",
      cov.get("missing") == [3, 5, 6] and cov.get("pending") == 1
      and cov.get("latest") == 7 and bool(cov.get("at")), cov)
check("b 覆盖情况只记结论、不落盘（没碰 watchlist/library 结构）",
      isinstance(core.TG_COVERAGE, dict) and cov["source"] == "tgsearch", cov.get("source"))
check("b 没有检查过的条目返回空（界面显示「还没检查过」）",
      core.tg_coverage_of({"id": "T-nope", "name": "没查过"}) == {})

print(f"\n{'全部通过' if not fail else f'失败 {fail} 项'}  （共 {total} 项）")
sys.exit(1 if fail else 0)
