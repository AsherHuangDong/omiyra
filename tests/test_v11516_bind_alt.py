# -*- coding: utf-8 -*-
"""v1.15.16 · 存量条目补绑「对面」：离线批量 + 每轮限额顺带认

用户原话：「之前的追更内容，由于之前绑定了固定的资源，这个怎么处理」。
老条目只绑了一侧（影库链接或 Telegram 频道），双侧比数里另一侧永远是空的；
而 1.15.15 只在「本侧补不动」时才去认对面，影库慢慢更也一直有得补 → 永远轮不到。

这里钉住：
1) `--bind-alt` 预览不动清单，只写报告（md + json），报告有表头/行/原因；
2) 已绑对面 / 退避中 / 没剧名的条目直接跳过，`--force` 才重认；
3) `--limit` 按「去认的条数」截断，可中途停可续；
4) `--apply` 才写清单：写前备份，只合并 alt / alt_lookup，别的字段一个字都不动；
5) 单条认失败（含抛异常）不影响后面的条目；
6) 每轮额度：`race_probe_reset` 充额度，`race_probe_take` 扣额度；
   本侧还有得补时只有额度没花完才顺带认对面（0 = 退回 1.15.15 旧口径）；
7) run_all 一轮开始时真的重置了额度，settings 默认 3。
"""
import json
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


def mk(name, kind="youzi", have=5, **kw):
    it = {"id": f"i-{name}", "name": name, "kind": kind, "season": 0,
          "have_upto": int(have), "enabled": True, "match": "",
          "source_id": "youzi" if kind != "telegram" else "",
          "url": "" if kind == "telegram" else "https://youzidj.com/dramas/x",
          "telegram_chat": "t.me/a" if kind == "telegram" else ""}
    it.update(kw)
    return it


work = Path(tempfile.mkdtemp(prefix="omiyra-v11516-"))
report_dir = work / "reports"
report_dir.mkdir(parents=True)

# 报告写到临时目录，别落到仓库/数据目录
real_tool_dir = core.TOOL_DIR


def run(cfg, **kw):
    kw.setdefault("report_dir", report_dir)
    kw.setdefault("sleep_s", 0)
    return core.bind_alt_batch(cfg, None, **kw)


def cfg_with(items, **settings):
    c = core.default_config()
    c["items"] = items
    c["settings"].update(settings)
    return c


# ---------------------------------------------------------------- 1) 预览不写清单
calls: list[str] = []
saved: list[dict] = []
orig_discover = core.discover_side
orig_save = core.save_config


def fake_discover(item, side, cfg, log=None):
    calls.append(f"{item['id']}:{side}")
    if log:
        log(f"  假认出 {item['name']}")
    core._alt_slot(item).setdefault(
        side, {"latest": 9, "title": item.get("name"), "at": core.now_text()})
    core._mark_alt_lookup(item, side)
    return True


core.discover_side = fake_discover
core.save_config = lambda cfg, keep_disk_settings=False: saved.append(cfg)

items = [mk("甲"), mk("乙"), mk("丙")]
info = run(cfg_with(items))
check(info["attempted"] == 3, "预览：三条都得去认")
check(info["hit"] == 3, "预览：三条都认出")
check(len(calls) == 3, "预览：discover_side 被调 3 次")
check(not saved, "预览：不许写清单（save_config 没被调）")
check(all(i.get("alt") for i in items), "预览：alt 只活在内存里（清单没写，见上一项）")
md = Path(info["report_md"])
js = Path(info["report_json"])
check(md.exists() and md.stat().st_size > 200, "预览：报告 md 写出来了")
check(js.exists(), "预览：报告 json 写出来了")
text = md.read_text(encoding="utf-8")
check("| # | 条目 |" in text, "报告：有表头")
check("甲" in text and "丙" in text, "报告：逐条都在")
check("仅预览，未写清单" in text, "报告：写明是预览")
data = json.loads(js.read_text(encoding="utf-8"))
check(data.get("attempted") == 3 and len(data.get("rows") or []) == 3, "报告 json：字段齐")
check(isinstance(data.get("eta_minutes"), float), "报告 json：有预计剩余分钟")

# ---------------------------------------------------------------- 2) 已绑 / 退避 / 没剧名 跳过
calls.clear()
bound = mk("已绑", alt={"telegram": {"telegram_chats": [{"chat": "t.me/b"}]}})
recent = mk("刚试过", alt_lookup={"telegram": core.time.time()})
empty = mk("")
info = run(cfg_with([bound, recent, empty]))
check(info["attempted"] == 0, "跳过：三种情况都不去认")
check(info["already"] == 1, "跳过：已绑对面算 already")
check(info["backoff"] == 1, "跳过：退避中算 backoff")
check(info["noname"] == 1, "跳过：没剧名算 noname")
check(not calls, "跳过：一条都没真搜")

calls.clear()
info = run(cfg_with([bound, recent, empty]), force=True)
check(info["attempted"] == 2, "force：已绑与退避都重认（没剧名仍跳过）")
check(len(calls) == 2, "force：discover_side 调 2 次")

# ---------------------------------------------------------------- 3) limit 截断
calls.clear()
info = run(cfg_with([mk(f"剧{n}") for n in range(1, 6)]), limit=2)
check(info["attempted"] == 2, "limit：只认 2 条")
check(len(calls) == 2, "limit：discover_side 只调 2 次")
check(len(info["rows"]) == 5, "limit：报告里所有条目都列（含没轮到的）")
check(info["eta_minutes"] >= 0, "limit：预计剩余时间不为负")

# ---------------------------------------------------------------- 4) 认不出 + 原因
def miss_discover(item, side, cfg, log=None):
    if log:
        log("  在 Telegram 里没找到「某某」的同剧")
    return False


core.discover_side = miss_discover
info = run(cfg_with([mk("认不出")]))
check(info["hit"] == 0, "认不出：hit = 0")
check("没找到" in info["rows"][0]["reason"], "认不出：原因带上了最后一句日志")
md_text = Path(info["report_md"]).read_text(encoding="utf-8")
check("认不出的原因" in md_text and "认不出" in md_text, "报告：认不出的条目进原因清单")

# ---------------------------------------------------------------- 5) 抛异常不影响别人
def boom_once(item, side, cfg, log=None):
    if item["name"] == "会炸":
        raise RuntimeError("会话库被占用")
    return fake_discover(item, side, cfg, log)


core.discover_side = boom_once
info = run(cfg_with([mk("会炸"), mk("正常")]))
check(info["rows"][0]["ok"] is False and "会话库被占用" in info["rows"][0]["reason"],
      "异常：该条记成没认出并带上原因")
check(info["rows"][1]["ok"] is True, "异常：后面的条目照常认")
check(info["hit"] == 1, "异常：只算认出 1 条")

# ---------------------------------------------------------------- 6) apply：备份 + 只合并 alt
victim = work / "watchlist.json"
disk_items = [mk("甲", have=7), mk("乙", have=8)]
victim.write_text(json.dumps({"settings": {"daily_time": "09:00"}, "items": disk_items},
                             ensure_ascii=False), encoding="utf-8")
core.save_config = orig_save
core.CONFIG_FILE = victim
orig_load = core.load_config
core.load_config = lambda: json.loads(victim.read_text(encoding="utf-8"))
core.discover_side = fake_discover

cfg = cfg_with([mk("甲"), mk("乙")])
cfg["items"][0]["have_upto"] = 99          # 故意跟磁盘不一样：apply 不许把它写回去
info = run(cfg, apply=True)
check(info.get("wrote") == 2, "apply：写入 2 条")
check(bool(info.get("backup")) and Path(info["backup"]).exists(), "apply：写前留了备份")
after = json.loads(victim.read_text(encoding="utf-8"))
by_name = {i["name"]: i for i in after["items"]}
check(by_name["甲"].get("alt"), "apply：甲有了对面的 alt")
check(by_name["甲"]["have_upto"] == 7, "apply：集数按磁盘的 7，没被内存里的 99 盖掉")
check(by_name["甲"].get("alt_lookup"), "apply：退避时间也一起写进去了")
check(after["settings"]["daily_time"] == "09:00", "apply：settings 仍是磁盘那份")
check("已写入清单 2 条" in Path(info["report_md"]).read_text(encoding="utf-8"),
      "报告：落盘后在 md 里留一句")

# 落盘后再跑一次：已经绑好的不再重复认
calls.clear()
info2 = run(cfg_with(after["items"]), apply=True)
check(info2["backoff"] == 2 and not calls, "apply 后重跑：刚认过的在退避里，不再白搜")

core.save_config = orig_save
core.load_config = orig_load

# ---------------------------------------------------------------- 7) side 指定
calls.clear()
core.discover_side = fake_discover
info = run(cfg_with([mk("甲", kind="telegram"), mk("乙")]), side="catalog")
check(info["rows"][0]["target"] == "catalog", "side=catalog：Telegram 条目去认影库侧")
check(calls and calls[0].endswith(":catalog"), "side=catalog：discover_side 收到 catalog")

# ---------------------------------------------------------------- 8) 每轮额度
cfg3 = cfg_with([mk("额度")], alt_lookup_per_run=2)
check(core.race_probe_reset(cfg3) == 2, "额度：按设置充值 2")
check(core.race_probe_take() and core.race_probe_take(), "额度：前两次扣得到")
check(not core.race_probe_take(), "额度：第三次扣不到")
check(core.race_probe_reset(cfg_with([], alt_lookup_per_run=0)) == 0, "额度：设 0 就是关")
check(not core.race_probe_take(), "额度：0 时一次都扣不到")
core._RACE_PROBE["left"] = None
check(not core.race_probe_take(), "额度：不在轮次里（None）不扣")
check(core.default_config()["settings"]["alt_lookup_per_run"] == 3, "默认额度 3")
check("race_probe_reset(cfg)" in core.inspect.getsource(core.run_all)
      if hasattr(core, "inspect") else "race_probe_reset(cfg)" in __import__("inspect").getsource(core.run_all),
      "run_all：一轮开始时重置额度")

# ---------------------------------------------------------------- 9) 比数里的额度接线
core.discover_side = fake_discover
sides = {}


def eps_upto(n):
    return [core.EpisodeRef(index=i, name=f"第{i}集", url=f"https://youzidj.com/dramas/x/{i}",
                            locked=False) for i in range(1, n + 1)]


mine = core.CheckResult(latest=13, episodes=eps_upto(13), note="", source_id="youzi",
                        source_url="https://youzidj.com/dramas/x")
their = core.CheckResult(latest=15, note="频道到第 15 集")


def fake_check_side(item, side, cfg, log, board=None):
    return mine if side == "catalog" else their


orig_check_side = core.check_side
core.check_side = fake_check_side

item = mk("比数", have=12)
cfg4 = cfg_with([item], alt_lookup_per_run=1)
core.race_probe_reset(cfg4)
calls.clear()
out = core.race_sides(item, cfg4, lambda m: None, 12, mine, "catalog")
check(bool(out), "额度比数：本侧有得补也顺带认了对面并比完")
check(calls and calls[0].endswith(":telegram"), "额度比数：认的是另一侧")
check(core._RACE_PROBE["left"] == 0, "额度比数：扣掉一个名额")

item2 = mk("比数2", have=12)
cfg5 = cfg_with([item2], alt_lookup_per_run=0)
core.race_probe_reset(cfg5)
calls.clear()
out2 = core.race_sides(item2, cfg5, lambda m: None, 12, mine, "catalog")
check(out2 is None, "额度 0：本侧有得补就不认对面（1.15.15 旧口径）")
check(not calls, "额度 0：一次都没搜")

core.check_side = orig_check_side
core.discover_side = orig_discover
core.TOOL_DIR = real_tool_dir


# ------------------------------------------------------------ 10) 单文件 exe 的分流白名单
import io as _io
import re as _re
import contextlib as _cl
import app as _app
import video_updater as _vu

_buf = _io.StringIO()
try:
    with _cl.redirect_stdout(_buf):
        _vu.main(["--help"])
except SystemExit:
    pass
_help_flags = set(_re.findall(r"^\s{2,}(--[a-z][a-z-]+)", _buf.getvalue(), _re.M))
check("--bind-alt" in _app.CLI_FLAGS, "exe 分流：--bind-alt 必须在 CLI_FLAGS 里（漏了会直接开界面）")
_typos = sorted(f for f in _app.CLI_FLAGS if f not in _help_flags)
check(not _typos, f"exe 分流：白名单里没有写错的参数，可疑的是 {_typos}")
check("--bind-alt" in _help_flags, "exe 分流：--bind-alt 确实在命令行参数里")
print(f"通过 {ok} 项" if not bad else f"通过 {ok} 项，失败 {len(bad)} 项")
for msg in bad:
    print("  ✗", msg)
print("test_v11516_bind_alt: 全部通过" if not bad else "test_v11516_bind_alt: 有失败")
sys.exit(0 if not bad else 1)
