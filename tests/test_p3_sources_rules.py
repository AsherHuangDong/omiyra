"""P3（来源适配器 + 规则引擎）的验证。

跑法：
    python tests\\test_p3_sources_rules.py

原则：
- 一律不联网：适配器里的 `check_source` / `fetch_items` 通过替换 `updater_core` 的
  对应函数来验"包壳是否真的调到了原函数、字段是否照搬"，绝不假造返回结构；
- 规则引擎是纯函数，直接喂上下文断言；
- 数据库用 %TEMP% 下的临时文件，不碰真实 library.db。

真机联网那一轮（用真实剧名跑聚合影库）不在本文件里，见汇报里的实测记录——
自动化测试里放网络请求会让别人一跑就红。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import updater_core as core                                   # noqa: E402
import adapters.sources as S                                  # noqa: E402
from adapters.sources.base import (DiscoveredItem, check_capabilities,  # noqa: E402
                                   fingerprint_of)
from engine import rule_engine as R                            # noqa: E402
from storage import database as db                            # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vu_p3_"))
DBP_A = TMP / "p3_a.db"
DBP_B = TMP / "p3_b.db"
DBP_OLD = TMP / "p3_old.db"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), str(detail)))
    print(("PASS  " if cond else "FAIL  ") + name + (f"   << {detail}" if not cond else ""))


# ==========================================================================
# A. 适配器：注册、能力、配置校验、包壳
# ==========================================================================
def test_adapters() -> None:
    ids = sorted(a.adapter_id for a in S.list_adapters())
    check("A1 三个适配器都注册了", ids == ["telegram", "yeguo", "youzi"], str(ids))

    all_ok = True
    for a in S.list_adapters():
        problems = check_capabilities(a.capabilities())
        all_ok = all_ok and not problems
        if problems:
            print("   ", a.adapter_id, problems)
    check("A2 能力声明齐全且类型正确（6 布尔 + 文本）", all_ok)

    enc = [a.capabilities().get("supports_encrypted_stream") for a in S.list_adapters()]
    check("A3 加密流能力一律 False（未做端到端验证）", all(v is False for v in enc), str(enc))

    youzi = S.get_adapter("youzi")
    check("A4 空配置报错", bool(youzi.validate_config({})))
    check("A5 野果链接挂在柚子下被拦住",
          any("不是柚子短剧" in p for p in youzi.validate_config(
              {"url": "https://yeguodj.com/dramas/x/"})))
    check("A6 正确域名通过", youzi.validate_config(
        {"url": "https://youzidj.com/dramas/x/"}) == [])
    check("A7 只给剧名也通过", youzi.validate_config({"query": "某部剧"}) == [])

    tg = S.get_adapter("telegram")
    check("A8 Telegram 空频道报错", bool(tg.validate_config({"chat": ""})))
    check("A9 Telegram 兼容 @名字", tg.validate_config({"chat": "@somewhere"}) == [])
    check("A10 Telegram 声明需要登录态",
          tg.capabilities()["requires_authentication"] is True
          and "bbolt" in tg.capabilities()["rate_limit_notes"])

    # 包壳验证：把引擎函数换掉，看适配器是不是真的调它、字段是不是照搬
    fake = core.CheckResult(latest=12, title="某剧", source_id="youzi",
                            source_url="https://youzidj.com/dramas/x/",
                            others=[{"source_id": "yeguo", "latest": 9}])
    called = {}

    def fake_check_catalog(item, cfg, log):
        called["item"] = item
        called["cfg"] = cfg
        return fake

    origin = core.check_catalog
    core.check_catalog = fake_check_catalog
    try:
        res = youzi.check_source({"name": "某剧", "url": "https://youzidj.com/dramas/x/"}, {"x": 1})
        check("A11 youzi.check_source 走的是 core.check_catalog 本体",
              res is fake and called.get("item", {}).get("name") == "某剧", str(called))
        items = youzi.to_discovered({"name": "某剧"}, res)
        di = items[0]
        check("A12 to_discovered 照搬 latest / url，不另算",
              di.metadata.get("latest") == 12 and di.item_uri == "https://youzidj.com/dramas/x/")
        check("A13 others 原样带进 metadata", di.metadata.get("others") == fake.others)
    finally:
        core.check_catalog = origin

    origin_tg = core.check_telegram
    core.check_telegram = lambda item, cfg, log: core.CheckResult(latest=5, title="频道剧")
    try:
        tg_res = tg.check_source({"name": "频道剧", "telegram_chat": "@c"}, {})
        di = tg.to_discovered({"name": "频道剧", "telegram_chat": "@c"}, tg_res)[0]
        check("A14 telegram.check_source 走的是 core.check_telegram 本体",
              tg_res.latest == 5 and di.metadata.get("chat") == "@c")
    finally:
        core.check_telegram = origin_tg

    check("A15 没有稳定 id 时用 fp: 前缀的指纹作唯一键",
          DiscoveredItem(source_id="youzi", title="t", item_uri="u").stable_key().startswith("fp:"))
    same = [DiscoveredItem(source_id="youzi", title="t", item_uri="u").row_id() for _ in range(2)]
    check("A16 同内容两次派生的行 id 一致（重复入库不会翻倍）", same[0] == same[1], str(same))
    check("A17 指纹只和入参有关",
          fingerprint_of("a", "b") == fingerprint_of("a", "b")
          and fingerprint_of("a", "b") != fingerprint_of("a", "c"))


# ==========================================================================
# B. source / discovered_item 表
# ==========================================================================
def test_sources_table() -> None:
    c = db.open_db(DBP_A)
    n1 = S.ensure_builtin_sources(c)
    n2 = S.ensure_builtin_sources(c)
    rows = db.list_sources(c)
    check("B1 内置来源补齐 3 条，再跑一次不新增", n1 == 3 and n2 == 0 and len(rows) == 3,
          f"{n1}/{n2}/{len(rows)}")

    db.upsert_source(c, {"id": "youzi", "adapter_id": "youzi", "name": "我的柚子",
                         "config_json": json.dumps({"query": "某剧"}), "enabled": False})
    row = db.get_source(c, "youzi")
    check("B2 改来源是更新不是新增",
          row["name"] == "我的柚子" and row["enabled"] == 0
          and db.table_counts(c)["source"] == 3, str(dict(row)))

    db.set_source_enabled(c, "youzi", True)
    check("B3 启停可切换", db.get_source(c, "youzi")["enabled"] == 1)

    db.record_source_check(c, "youzi", "error", "网络超时", "")
    row = db.get_source(c, "youzi")
    check("B4 检查结果落库（状态/错误/时间）",
          row["status"] == "error" and row["last_error"] == "网络超时"
          and bool(row["last_check_at"]), str(dict(row)))

    di = DiscoveredItem(source_id="youzi", title="某剧", item_uri="https://youzidj.com/x/")
    n = db.upsert_discovered_many(c, [di.as_row()])
    check("B5 发现条目写入 1 条", n == 1 and db.table_counts(c)["discovered_item"] == 1)

    di2 = DiscoveredItem(source_id="youzi", title="某剧（新标题）", item_uri="https://youzidj.com/x/")
    db.upsert_discovered_many(c, [di2.as_row()])
    rows = db.list_discovered(c)
    check("B6 同来源同键再写是更新（唯一约束生效，不翻倍）",
          len(rows) == 1 and rows[0]["title"] == "某剧（新标题）", str(rows))

    other = DiscoveredItem(source_id="yeguo", title="某剧", item_uri="https://yeguodj.com/x/")
    db.upsert_discovered_many(c, [other.as_row()])
    check("B7 不同来源的同名条目算两条", db.table_counts(c)["discovered_item"] == 2)

    db.upsert_source(c, {"id": "mine", "adapter_id": "youzi", "name": "自建来源"})
    db.upsert_discovered_many(c, [DiscoveredItem(source_id="mine", title="x").as_row()])
    before = db.table_counts(c)["discovered_item"]
    db.delete_source(c, "mine")
    after = db.table_counts(c)["discovered_item"]
    check("B8 删来源会级联删它的发现条目", before == 3 and after == 2, f"{before}->{after}")
    c.close()


# ==========================================================================
# C. 规则引擎
# ==========================================================================
def test_rules() -> None:
    builtin = dict(R.DEFAULT_RULE)
    res = R.evaluate([builtin], {"title": "随便什么"})
    check("C1 内置规则无条件 → 全部匹配",
          res[0]["matched"] is True and res[0]["summary"].startswith("没有条件"), str(res[0]))

    rule = {"id": "r1", "name": "修仙类",
            "conditions": [{"type": "title_contains", "value": "修仙"},
                           {"type": "size_min", "value": "100"}],
            "actions": {"create_task": True, "target_dir": "", "naming": ""}}
    hit = R.evaluate([rule], {"title": "修仙狂徒1-10.mp4", "size_bytes": 300 * 1024 * 1024})
    miss = R.evaluate([rule], {"title": "修仙狂徒1-10.mp4", "size_bytes": 10 * 1024 * 1024})
    check("C2 AND：条件全满足才命中", hit[0]["matched"] and not miss[0]["matched"],
          str([(r["matched"]) for r in (hit + miss)]))

    or_rule = {"id": "r2", "name": "或", "logic": "or",
               "conditions": [{"type": "title_contains", "value": "修仙"},
                              {"type": "source_in", "value": "telegram"}]}
    got = R.evaluate([or_rule], {"title": "都市爱情", "source_id": "telegram"})
    check("C3 OR：任一满足即命中", got[0]["matched"] is True)

    ci = R.evaluate([{"name": "大小写", "conditions": [
        {"type": "title_contains", "value": "abc"}]}], {"title": "ABC 剧"})
    check("C4 标题匹配不分大小写", ci[0]["matched"] is True)

    ex = R.evaluate([{"name": "排除花絮", "conditions": [
        {"type": "title_not_contains", "value": "花絮"}]}],
        {"title": "某剧 花絮合集"})
    check("C5 标题不含：命中排除词就不通过", ex[0]["matched"] is False)
    check("C5b 原因写清楚了命中的词", "花絮" in ex[0]["conditions"][0]["why"],
          ex[0]["conditions"][0]["why"])

    ext = R.evaluate([{"name": "只 mp4", "conditions": [{"type": "ext_in", "value": "mp4,.mkv"}]}],
                     {"title": "x", "filename": "a.MKV"})
    check("C6 扩展名：带点/不带点、大小写都能认", ext[0]["matched"] is True,
          ext[0]["conditions"][0]["why"])
    ext_no = R.evaluate([{"name": "只 mp4", "conditions": [{"type": "ext_in", "value": "mp4"}]}],
                        {"title": "x", "filename": "a.avi"})
    check("C7 扩展名不符 → 不通过", ext_no[0]["matched"] is False)

    edge = R.evaluate([{"name": "≥100", "conditions": [{"type": "size_min", "value": "100"}]}],
                      {"title": "x", "size_bytes": 100 * 1024 * 1024})
    check("C8 大小边界（正好 100MB）算通过", edge[0]["matched"] is True)
    none_size = R.evaluate([{"name": "≥100", "conditions": [
        {"type": "size_min", "value": "100"}]}], {"title": "x"})
    check("C9 没有大小信息 → 不通过且说明原因",
          none_size[0]["matched"] is False and "没有大小信息" in none_size[0]["conditions"][0]["why"])

    src = R.evaluate([{"name": "只看柚子", "conditions": [
        {"type": "source_in", "value": "youzi, yeguo"}]}], {"title": "x", "source_id": "yeguo"})
    check("C10 来源过滤（逗号+空格都能分）", src[0]["matched"] is True)

    unknown = R.evaluate([{"name": "怪条件", "conditions": [
        {"type": "moon_phase", "value": "full"}]}], {"title": "x"})
    check("C11 未知条件类型 → 不通过，且把原因写出来（不静默放行）",
          unknown[0]["matched"] is False
          and "未知条件类型" in unknown[0]["conditions"][0]["why"],
          str(unknown[0]))

    off = R.evaluate([{"name": "停用的", "enabled": False, "conditions": []}], {"title": "x"})
    check("C12 停用规则仍在结果里但 matched=False",
          len(off) == 1 and off[0]["matched"] is False and off[0]["enabled"] is False)

    rules = [builtin, rule]
    check("C13 matched_rules 只留命中的",
          len(R.matched_rules(rules, {"title": "修仙", "size_bytes": 200 * 1024 * 1024})) == 2)
    act = R.first_action([{"name": "停用", "enabled": False, "actions": {"create_task": False}},
                          {"name": "开", "actions": {"create_task": True}}], {"title": "x"})
    check("C14 first_action 取第一条命中的动作", act == {"create_task": True,
                                                       "target_dir": "", "naming": ""}, str(act))
    check("C15 没有规则时 first_action 为 None（不建任务）",
          R.first_action([], {"title": "x"}) is None)

    probs = R.validate_rule({"name": "", "conditions": [
        {"type": "size_min", "value": "abc"}, {"type": "nope", "value": "1"},
        {"type": "ext_in", "value": ""}]})
    check("C16 校验能报出：空名/非数字/未知类型/空值/缺动作", len(probs) == 5, str(probs))
    check("C17 好规则校验通过", R.validate_rule(rule) == [])

    text = R.describe_rule(rule)
    check("C18 摘要含条件与动作", "修仙" in text and "建任务" in text, text)


# ==========================================================================
# D. 规则持久化
# ==========================================================================
def test_rule_store() -> None:
    c = db.open_db(DBP_B)
    rules = R.load_rules(c)
    check("D1 没存过时回落内置规则",
          len(rules) == 1 and rules[0]["id"] == R.BUILTIN_RULE_ID)

    custom = {"id": "r9", "name": "自建", "conditions": [{"type": "ext_in", "value": "mp4"}],
              "actions": {"create_task": False, "target_dir": "", "naming": ""}}
    saved = R.save_rules(c, [custom])
    check("D2 保存时自动补上内置规则", len(saved) == 2 and saved[0]["builtin"] is True)
    again = R.load_rules(c)
    check("D3 读回来一致（条件/动作都在）",
          len(again) == 2 and again[1]["conditions"][0]["value"] == "mp4"
          and again[1]["actions"]["create_task"] is False, str(again))

    db.set_setting(c, R.RULE_SETTING_KEY, "{ 这不是 json")
    bad = R.load_rules(c)
    check("D4 坏 JSON 回落内置规则且不抛异常", len(bad) == 1 and bad[0]["builtin"] is True)

    db.set_setting(c, R.RULE_SETTING_KEY, json.dumps({"version": 1, "rules": []}))
    empty = R.load_rules(c)
    check("D5 存成空列表也会补回内置规则", len(empty) == 1 and empty[0]["builtin"] is True)

    # 测试模式无副作用：判定前后库里的行数不变
    R.save_rules(c, [custom])
    before = db.table_counts(c)
    R.evaluate(R.load_rules(c), {"title": "任意", "size_bytes": 1024})
    after = db.table_counts(c)
    check("D6 判定（测试模式）不改库", before == after, f"{before} -> {after}")
    c.close()


# ==========================================================================
# E. v1 → v2 迁移
# ==========================================================================
def test_schema_upgrade() -> None:
    # 手工造一个 v1 库：只跑第一条迁移 + 一条旧数据
    import sqlite3

    raw = sqlite3.connect(str(DBP_OLD))
    raw.executescript(db.MIGRATIONS[0][1])
    raw.execute("INSERT INTO schema_migrations(version, applied_at, note) VALUES (1,?,?)",
                (db.now_text(), "migration 1"))
    raw.execute("INSERT INTO asset(id,title,season,media_type,kind,have_upto,enabled,status,"
                "created_at,updated_at) VALUES ('a1','旧资产',1,'video','youzi',3,1,'active',?,?)",
                (db.now_text(), db.now_text()))
    raw.commit()
    raw.close()

    c = db.open_db(DBP_OLD)
    # 跟着 db.SCHEMA_VERSION 走：加迁移时不用逐个改测试
    check(f"E1 旧库自动升到 v{db.SCHEMA_VERSION}",
          db.schema_version(c) == db.SCHEMA_VERSION, str(db.schema_version(c)))
    check("E2 升级不丢数据", c.execute("SELECT title FROM asset WHERE id='a1'").fetchone()[0] == "旧资产")
    counts = db.table_counts(c)
    check("E3 新表就位（source / discovered_item 都是 0 行）",
          counts.get("source") == 0 and counts.get("discovered_item") == 0, str(counts))
    c.close()


def main() -> int:
    test_adapters()
    test_sources_table()
    test_rules()
    test_rule_store()
    test_schema_upgrade()
    failed = [r for r in RESULTS if not r[1]]
    print()
    print(f"共 {len(RESULTS)} 项，失败 {len(failed)} 项")
    if failed:
        for name, _, detail in failed:
            print(f"  失败：{name}  {detail}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    code = main()
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
