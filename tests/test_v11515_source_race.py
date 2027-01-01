# -*- coding: utf-8 -*-
"""v1.15.15 · 双侧比数：同一部剧「影库」和「Telegram」谁更新就用谁

用户原话：「由于无论是聚合影库还是 telegram 都有可能不是最新的，但是我要找到最新的那个」。
以前 kind 是唯一身份：Telegram 条目只查频道、影库条目只查页面，两边从不比，于是
「影库停在第 12 集、频道已经到第 15 集」这种条目会一直停在 12 集。

这里钉住：
1) 选侧规则：本地下一集谁真的有优先，其次比最新集数，全平沿用上次那侧；
2) 切侧无损：last_message_id / sources 跟着各自那一侧走，来回切不丢；
3) 认对面：影库侧按剧名找同剧页（≥0.95、季号对得上），Telegram 侧按统一搜索
   （≥0.86、季号对得上），认不出就不绑、并按 alt_lookup_hours 退避；
4) 成本：本侧有得补时不去搜对面；
5) 接线：影库停更 / 读不出来时 run_item 真的改用Telegram 取片，并落 source_race 快照；
   关掉 settings.source_race 就完全退回旧行为。
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import updater_core as core  # noqa: E402

ok = 0
bad: list[str] = []


def check(cond, msg):
    global ok
    if cond:
        ok += 1
    else:
        bad.append(msg)


def tg_rec(ep, mid, size=5 * 1024 * 1024, dur=600):
    return {"id": int(mid), "file": f"ep{ep}.mp4", "ep": int(ep), "exact": True,
            "dur": int(dur), "size": int(size), "chat": "t.me/a", "chat_id": -1001}


def eps_upto(n, locked=()):
    return [core.EpisodeRef(index=i, name=f"第{i}集", url=f"https://youzidj.com/dramas/x/{i}",
                            locked=i in locked) for i in range(1, n + 1)]


def cat_check(n, locked=()):
    return core.CheckResult(latest=n, episodes=eps_upto(n, locked),
                            note=f"[柚子短剧] 共 {n} 集，最新第 {n} 集",
                            source_id="youzi", source_url="https://youzidj.com/dramas/x")


def tg_check(ep_list):
    res = core.CheckResult(latest=max(ep_list) if ep_list else 0,
                           new_messages=[tg_rec(e, 1000 + e) for e in ep_list],
                           note=f"频道里到第 {max(ep_list) if ep_list else 0} 集")
    res.latest_msg = 2000 + (max(ep_list) if ep_list else 0)
    return res


work = Path(tempfile.mkdtemp(prefix="omiyra-v11515-"))
mat = work / "material"
mat.mkdir(parents=True)
cfg = core.default_config()
cfg["settings"]["material_dir"] = str(mat)

TG_BIND = {"telegram_chat": "", "last_message_id": 0, "match": "",
           "telegram_chats": [{"chat": "t.me/a", "chat_id": -1001, "title": "频道A"}]}
CAT_BIND = {"source_id": "youzi", "url": "https://youzidj.com/dramas/x",
            "source_title": "双生", "sources": [], "sources_at": ""}


def base_item(**kw):
    it = {"id": "x", "name": "双生", "kind": "youzi", "season": 1, "have_upto": 12,
          "url": "https://youzidj.com/dramas/x", "source_id": "youzi",
          "source_title": "双生", "sources": [], "sources_at": "2027-01-01 10:00",
          "telegram_chat": "", "telegram_chats": [], "last_message_id": 0,
          "auto_merge": False, "material_dir": str(mat), "alt": {}, "alt_lookup": {}}
    it.update(kw)
    return it


# ---------------------------------------------------------------- 1) 选侧规则
check(core.pick_newest([{"side": "catalog", "latest": 12, "next": True},
                        {"side": "telegram", "latest": 15, "next": True}],
                       prefer="catalog")["side"] == "telegram",
      "两边都能补时，谁最新用谁（15 > 12 该用 Telegram）")
check(core.pick_newest([{"side": "catalog", "latest": 12, "next": True},
                        {"side": "telegram", "latest": 15, "next": False}],
                       prefer="telegram")["side"] == "catalog",
      "对面 latest 更大但缺本地下一集时，仍用能接着补的那一侧（不能被假最新卡住）")
check(core.pick_newest([{"side": "catalog", "latest": 15, "next": True},
                        {"side": "telegram", "latest": 15, "next": True}],
                       prefer="telegram")["side"] == "telegram",
      "全平沿用上次那侧（prefer=telegram）")
check(core.pick_newest([{"side": "catalog", "latest": 15, "next": False},
                        {"side": "telegram", "latest": 12, "next": False}],
                       prefer="telegram")["side"] == "catalog",
      "两边都没有下一集时就比最新集数（15 > 12）")

# ---------------------------------------------------------------- 2) 单侧信号
sig = core.side_signal(cat_check(13), "catalog", 12)
check(sig["next"] is True and sig["latest"] == 13, f"影库第 13 集在且未锁 → 能补，实际 {sig}")
sig = core.side_signal(cat_check(13, locked=(13,)), "catalog", 12)
check(sig["next"] is False, f"影库第 13 集锁着 → 不算能补，实际 {sig}")
sig = core.side_signal(tg_check([13, 14, 15]), "telegram", 12)
check(sig["next"] is True and sig["latest"] == 15, f"频道有第 13 集 → 能补，实际 {sig}")
sig = core.side_signal(tg_check([14, 15]), "telegram", 12)
check(sig["next"] is False and sig["latest"] == 15, f"频道缺第 13 集 → 不能补，实际 {sig}")

# ---------------------------------------------------------------- 3) 切侧无损
item = base_item(id="swap")
item["sources"] = [{"source_id": "yeguo", "url": "https://yeguodj.com/drama/detail/1"}]
item["alt"] = {"telegram": dict(TG_BIND)}
check(core.side_ready(item, "telegram") is True, "alt 里绑了频道 → Telegram 侧算就绪")
check(core.side_ready(item, "catalog") is True, "正在用的一侧永远算就绪")
check(core.activate_side(item, "telegram") is True, "切到 Telegram 侧应返回 True（真的换了）")
check(item["kind"] == "telegram" and item["telegram_chats"], f"切后 kind/频道要就位：{item['kind']}")
check(not item["url"], "切走后 item 本体不该还挂着影库链接（两侧字段不许混用）")
check(item["alt"]["catalog"]["url"] == "https://youzidj.com/dramas/x"
      and item["alt"]["catalog"]["sources"], "影库身份（含候选源）要整组收进 alt")
item["last_message_id"] = 1500
check(core.activate_side(item, "telegram") is False, "切到正在用的同一侧返回 False（没换）")
core.activate_side(item, "catalog")
check(item["kind"] == "youzi" and item["url"] == "https://youzidj.com/dramas/x",
      f"切回影库后链接要还原，实际 {item.get('url')}")
check(item["sources"], "切回影库后候选源要还原")
check(item["alt"]["telegram"]["last_message_id"] == 1500,
      f"Telegram 基线要跟着那一侧存着，实际 {item['alt']['telegram']}")
core.activate_side(item, "telegram")
check(int(item["last_message_id"]) == 1500,
      f"再切回 Telegram 时基线要还原，实际 {item.get('last_message_id')}")
core.activate_side(item, "catalog")

# 「频道留空＝不限频道」也是一种身份：切走后还能切回来
unl = base_item(id="unl", kind="telegram", telegram_chat="", telegram_chats=[],
                last_message_id=77, url="https://youzidj.com/dramas/x")
unl["alt"] = {}
core.stash_side(unl, "telegram")
unl["kind"] = "youzi"
unl["url"] = "https://youzidj.com/dramas/x"
check(core.side_ready(unl, "telegram") is True,
      "不限频道的 Telegram 条目切到影库后仍算有身份（不能就此回不去）")

# ---------------------------------------------------------------- 4) 认对面：影库 → Telegram
real_search = core._tg_search_candidates
real_exists = core.tgsearch_exe


def fake_search_bind(chat, name, cfg_, say, max_candidates=8, query_limit=4):
    return [
        {"kind": "telegram", "chat": "t.me/other", "chat_title": "别的频道",
         "title": "双生兄弟", "url": "", "latest": 99, "episodes": 60, "score": 0.70},
        {"kind": "telegram", "chat": "t.me/a", "chat_title": "频道A",
         "title": "双生第二季", "url": "", "latest": 40, "episodes": 20, "score": 0.95},
        {"kind": "telegram", "chat": "t.me/a", "chat_title": "频道A",
         "title": "双生", "url": "", "latest": 15, "episodes": 15, "score": 0.93},
    ]


core._tg_search_candidates = fake_search_bind
core.tgsearch_exe = lambda cfg_: Path(sys.executable)
try:
    it2 = base_item(id="bind-tg", alt={})
    got = core.discover_side(it2, "telegram", cfg, lambda _m: None)
finally:
    core._tg_search_candidates = real_search
    core.tgsearch_exe = real_exists
check(got is True, "按剧名在 Telegram 里认出同剧应返回 True")
check(it2["alt"]["telegram"]["telegram_chat"] == "t.me/a",
      f"该绑到频道A，实际 {it2['alt']['telegram']}")
check(it2["alt"]["telegram"]["latest"] == 15,
      f"0.95 那条是「第二季」季号不对要跳过；应绑第 15 集那条，实际 {it2['alt']['telegram']}")
check(int(it2["alt"]["telegram"]["last_message_id"]) == 0,
      "新绑的 Telegram 侧基线从 0 起（第一次按集数补，不当作已看过）")

# 找不到就别绑，且要按 alt_lookup_hours 退避
it4 = base_item(id="bind-none", name="查无此剧", kind="telegram", url="", source_id="youzi",
                telegram_chat="", telegram_chats=[{"chat": "t.me/a", "chat_id": -1001}])
core._tg_search_candidates = lambda *a, **k: []
core.tgsearch_exe = lambda cfg_: Path(sys.executable + ".nope")
try:
    check(core.discover_side(it4, "telegram", cfg, None) is False, "没有搜索工具就不绑")
finally:
    core._tg_search_candidates = real_search
    core.tgsearch_exe = real_exists
check("telegram" not in (it4.get("alt") or {}), f"失败不该留下半截身份，实际 {it4.get('alt')}")
check(core._alt_lookup_due(it4, "telegram", cfg) is False,
      "刚找过（哪怕没找到）要退避，别每轮都重新搜一遍")

# ---------------------------------------------------------------- 5) 认对面：Telegram → 影库
real_catalog = core.juhe_catalog
real_detail = core._cached_detail
real_eps_of = core._episodes_of


class _Src:
    def __init__(self, sid, name):
        self.id, self.name = sid, name


class _Entry:
    def __init__(self, title, url):
        self.title, self.url = title, url


class _Sec:
    def __init__(self, items):
        self.items = items


class _Page:
    def __init__(self, items):
        self.sections = [_Sec(items)]


class _Catalog:
    def __init__(self, items):
        self.items = items

    def search_all(self, query):
        return [(_Src("youzi", "柚子短剧"), _Page(self.items), None)]


def fake_eps_of(detail, season_no):
    second = "s2" in detail["url"]
    return ({"name": "第二季" if second else "第一季"},
            "第二季" if second else "第一季",
            eps_upto(40) if second else eps_upto(12))


core.juhe_catalog = lambda: _Catalog([
    _Entry("双生兄弟篇", "https://youzidj.com/dramas/other"),
    _Entry("双生第二季", "https://youzidj.com/dramas/s2"),
    _Entry("双生", "https://youzidj.com/dramas/x"),
])
core._cached_detail = lambda catalog, sid, url: {"url": url}
core._episodes_of = fake_eps_of
try:
    it3 = base_item(id="bind-cat", kind="telegram", url="", source_id="youzi",
                    telegram_chat="", telegram_chats=[{"chat": "t.me/a", "chat_id": -1001}])
    got = core.discover_side(it3, "catalog", cfg, lambda _m: None)
finally:
    core.juhe_catalog = real_catalog
    core._cached_detail = real_detail
    core._episodes_of = real_eps_of
check(got is True, "Telegram 条目按剧名应能在影库认出同剧")
check(it3["alt"]["catalog"]["url"] == "https://youzidj.com/dramas/x",
      f"该绑到第一季那一页（「第二季」季号不对要跳过），实际 {it3['alt']['catalog']}")
check(it3["alt"]["catalog"]["latest"] == 12, f"最新应是 12，实际 {it3['alt']['catalog']}")

# ---------------------------------------------------------------- 6) 成本：本侧有得补就不搜对面
checked: list[str] = []
calls: list[list[int]] = []
logs: list[str] = []


def fake_check_catalog(item, cfg_, log=None):
    checked.append("catalog")
    return cat_check(13)


def fake_check_tg(item, cfg_, log=None, progress=None):
    checked.append("telegram")
    return tg_check([13, 14, 15])


def fake_download(item, fresh, cfg_, log, progress=None):
    calls.append([int(m.get("ep") or 0) for m in fresh])
    out = []
    for m in fresh:
        p = mat / f"{core.safe_name(item['name'])}-{int(m['ep'])}.mp4"
        p.write_bytes(b"\0" * 1024)
        out.append(p)
    return out


real_cc, real_tg = core.check_catalog, core._tg_check_cached
real_dl, real_stale = core.download_telegram, core._sources_stale
real_search2 = core._tg_search_candidates
core.check_catalog = fake_check_catalog
core._tg_check_cached = fake_check_tg
core.download_telegram = fake_download
core._sources_stale = lambda item: False
try:
    def boom(*a, **k):
        raise AssertionError("这一侧还没绑身份、本侧又有得补，不该去搜对面")

    core._tg_search_candidates = boom
    # a) 对面已经绑好：每轮都真比（这正是「找到最新的那个」要的），15 > 13 → 用 Telegram
    it5 = base_item(id="bound", alt={"telegram": dict(TG_BIND)})
    raced5 = core.race_sides(it5, cfg, logs.append, 12, cat_check(13), "youzi")
    check(raced5 is not None and raced5["side"] == "telegram",
          f"对面已绑好时本侧即便有得补也要比一比，谁新用谁，实际 {raced5 and raced5['side']}")
    check("telegram" in checked, "对面已绑好时该真去查一次 Telegram")
    # b) 对面没绑：本侧有得补就先补，不去搜对面（省一次全局搜）
    checked.clear()
    it5b = base_item(id="unbound", alt={})
    raced5b = core.race_sides(it5b, cfg, logs.append, 12, cat_check(13), "youzi")
    check(raced5b is None, f"对面没绑且本侧有得补 → 不选侧，实际 {raced5b}")
    check("telegram" not in checked, "对面没绑且本侧有得补时不该查 Telegram")
    core._tg_search_candidates = real_search2
finally:
    core.check_catalog, core._tg_check_cached = real_cc, real_tg
    core.download_telegram, core._sources_stale = real_dl, real_stale
    core._tg_search_candidates = real_search2

# ---------------------------------------------------------------- 7) 接线：影库停更 → 真的改用Telegram
calls.clear()
checked.clear()
logs.clear()
core.check_catalog = lambda item, cfg_, log=None: cat_check(12)
core._tg_check_cached = fake_check_tg
core.download_telegram = fake_download
core._sources_stale = lambda item: False
try:
    it6 = base_item(id="race-a", alt={"telegram": dict(TG_BIND)})
    res6 = core.run_item(it6, cfg, {"items": {}}, logs.append)
finally:
    core.check_catalog, core._tg_check_cached = real_cc, real_tg
    core.download_telegram, core._sources_stale = real_dl, real_stale
check(calls == [[13, 14, 15]], f"影库只到 12 集时该改用Telegram 补 13–15，实际 {calls}")
check(it6["kind"] == "telegram", f"这次用的是 Telegram，kind 要如实写，实际 {it6['kind']}")
race = it6.get("source_race") or {}
check(race.get("used") == "telegram", f"要落 source_race 快照（used=telegram），实际 {race}")
check(int((race.get("sides") or {}).get("catalog", {}).get("latest") or 0) == 12
      and int((race.get("sides") or {}).get("telegram", {}).get("latest") or 0) == 15,
      f"快照里两侧集数都要在，实际 {race.get('sides')}")
check("改用Telegram" in str(race.get("why") or ""), f"快照要写清为什么改侧，实际 {race.get('why')}")
line = core.race_line(it6)
check("双侧比数" in line and "影库 第 12 集" in line and "Telegram 第 15 集" in line
      and "用 Telegram" in line, f"详情里那句话要能读出来，实际 {line!r}")
check(core.race_line(base_item(id="no-race")) == "", "没比过的条目不该显示双侧比数")
check(res6.get("status") == "ok" and "已下载" in str(res6.get("message")),
      f"结果应报已下载，实际 {res6.get('status')} / {res6.get('message')}")
check(it6["alt"]["catalog"]["url"] == "https://youzidj.com/dramas/x",
      "切到 Telegram 后影库身份仍留在 alt（下次还要比）")
check(any("双侧比数" in line for line in logs), "日志要留下双侧比数这一行")

# 反方向：Telegram 停了 → 改用影库（这轮只测选侧，不拉影库的片）
logs.clear()
core.check_catalog = lambda item, cfg_, log=None: cat_check(13)
core._tg_check_cached = lambda item, cfg_, log=None, progress=None: tg_check([])
core._sources_stale = lambda item: False
try:
    it8 = base_item(id="race-d", kind="telegram", url="", source_id="youzi",
                    telegram_chat="", telegram_chats=[{"chat": "t.me/a", "chat_id": -1001}])
    it8["alt"] = {"catalog": dict(CAT_BIND)}
    raced8 = core.race_sides(it8, cfg, logs.append, 12, tg_check([]), "telegram")
finally:
    core.check_catalog, core._tg_check_cached = real_cc, real_tg
    core._sources_stale = real_stale
check(raced8 is not None and raced8["side"] == "catalog",
      f"频道没新集、影库还有第 13 集 → 该改用影库，实际 {raced8}")
check(it8["kind"] == "youzi" and it8["url"] == "https://youzidj.com/dramas/x",
      f"改用影库后条目要真切过去（kind/url），实际 {it8['kind']} / {it8['url']}")
check(it8["alt"]["telegram"]["telegram_chats"], "切走后 Telegram 身份要留在 alt")

# ---------------------------------------------------------------- 8) 影库读不出来 → 退回 Telegram
calls.clear()
logs.clear()
core.check_catalog = lambda item, cfg_, log=None: core.CheckResult(error="剧集页打不开")
core._tg_check_cached = fake_check_tg
core.download_telegram = fake_download
core._sources_stale = lambda item: False
try:
    it7 = base_item(id="race-b", alt={"telegram": dict(TG_BIND)})
    res7 = core.run_item(it7, cfg, {"items": {}}, logs.append)
finally:
    core.check_catalog, core._tg_check_cached = real_cc, real_tg
    core.download_telegram, core._sources_stale = real_dl, real_stale
check(calls == [[13, 14, 15]], f"影库读不出来时该改用Telegram，实际 {calls}")
check(res7.get("status") == "ok", f"一侧失败不该整条失败，实际 {res7.get('status')} / {res7.get('message')}")
check(any("改用Telegram" in line for line in logs), f"日志要说明换了一侧，实际 {logs[:6]}")

# ---------------------------------------------------------------- 9) 开关关掉 = 旧行为
calls.clear()
checked.clear()
cfg_off = core.default_config()
cfg_off["settings"]["material_dir"] = str(mat)
cfg_off["settings"]["source_race"] = False
core.check_catalog = lambda item, cfg_, log=None: cat_check(12)
core._tg_check_cached = fake_check_tg
core.download_telegram = fake_download
core._sources_stale = lambda item: False
try:
    it9 = base_item(id="race-off", alt={"telegram": dict(TG_BIND)})
    res9 = core.run_item(it9, cfg_off, {"items": {}}, logs.append)
finally:
    core.check_catalog, core._tg_check_cached = real_cc, real_tg
    core.download_telegram, core._sources_stale = real_dl, real_stale
check(not calls, f"关掉 source_race 就不该跨侧取片，实际 {calls}")
check("telegram" not in checked, "关掉 source_race 就不该查另一侧")
check(res9.get("message") == "已是最新", f"关掉后按旧口径报，实际 {res9.get('message')}")
check(it9["kind"] == "youzi", "关掉后 kind 不该被改")

shutil.rmtree(work, ignore_errors=True)
print(f"通过 {ok} 项")
if bad:
    for msg in bad:
        print("  ✗", msg)
    raise SystemExit(1)
print("test_v11515_source_race: 全部通过")

