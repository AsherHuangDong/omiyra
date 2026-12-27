# -*- coding: utf-8 -*-
"""规则引擎（P3 / T3.7）。

设计约束（来自 docs/03 §规则、docs/05「Rule-driven」）：

- 纯函数判定：`evaluate()` 只读上下文，不写库、不建任务。界面的"测试模式"就是它；
- 条件类型只做实测能支撑的六种：标题含 / 标题不含 / 扩展名 / 大小区间 / 来源；
- 未知条件类型**不通过**，并且把原因写出来——不能静默放行；
- 没有配规则时的行为必须和现在完全一致：一条内置规则、无任何条件、动作是"建任务"。

正因为内置规则无条件是"全部匹配"，P3 不改 `run_all` 的任何判定——
`smart_search`（只输剧名自动找源）仍然按现状跑，规则是叠加在上面的开关。
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Iterable, Optional

RULE_SETTING_KEY = "rules"

CONDITION_TYPES = (
    "title_contains",
    "title_not_contains",
    "ext_in",
    "size_min",
    "size_max",
    "source_in",
)

CONDITION_LABELS = {
    "title_contains": "标题包含",
    "title_not_contains": "标题不含",
    "ext_in": "扩展名是",
    "size_min": "大小不小于(MB)",
    "size_max": "大小不超过(MB)",
    "source_in": "来源是",
}

BUILTIN_RULE_ID = "builtin-smart-search"

DEFAULT_RULE: dict = {
    "id": BUILTIN_RULE_ID,
    "name": "内置：只输剧名自动找源",
    "enabled": True,
    "builtin": True,
    "logic": "and",
    "conditions": [],
    "actions": {"create_task": True, "target_dir": "", "naming": ""},
}


def rule_row_id(name: str) -> str:
    return "r-" + hashlib.sha1(str(name).encode("utf-8")).hexdigest()[:12]


def _split_values(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        parts = [str(v) for v in value]
    else:
        text = str(value or "").replace("，", ",").replace("、", ",")
        parts = text.split(",")
    return [p.strip() for p in parts if p.strip()]


def normalize_actions(actions: Any) -> dict:
    src = actions if isinstance(actions, dict) else {}
    return {
        "create_task": bool(src.get("create_task", True)),
        "target_dir": str(src.get("target_dir") or ""),
        "naming": str(src.get("naming") or ""),
    }


def normalize_rule(rule: dict) -> dict:
    """补默认值。**不认识的条件类型保留下来**，由判定环节报"不通过 + 原因"。

    早先的写法是把未知类型直接丢掉，结果那条规则变成"无条件"→全部匹配，
    正好是我们最不想要的静默放行。宁可让用户看到"未知条件类型，按不通过处理"。
    """
    src = rule if isinstance(rule, dict) else {}
    conditions = []
    for cond in src.get("conditions") or []:
        if not isinstance(cond, dict):
            continue
        ctype = str(cond.get("type") or "").strip()
        if not ctype:
            continue
        conditions.append({"type": ctype, "value": cond.get("value", "")})
    name = str(src.get("name") or "").strip() or "未命名规则"
    logic = str(src.get("logic") or "and").strip().lower()
    if logic not in ("and", "or"):
        logic = "and"
    return {
        "id": str(src.get("id") or rule_row_id(name)),
        "name": name,
        "enabled": bool(src.get("enabled", True)),
        "builtin": bool(src.get("builtin", False)),
        "logic": logic,
        "conditions": conditions,
        "actions": normalize_actions(src.get("actions")),
    }


def validate_rule(rule: dict) -> list[str]:
    """给界面用的问题清单；空表示可用。"""
    problems: list[str] = []
    src = rule if isinstance(rule, dict) else {}
    if not str(src.get("name") or "").strip():
        problems.append("规则要有名字")
    for idx, cond in enumerate(src.get("conditions") or [], start=1):
        if not isinstance(cond, dict):
            problems.append(f"第 {idx} 个条件格式不对")
            continue
        ctype = str(cond.get("type") or "").strip()
        if ctype not in CONDITION_TYPES:
            problems.append(f"第 {idx} 个条件类型不认识：{ctype or '(空)'}")
            continue
        value = cond.get("value")
        if ctype in ("size_min", "size_max"):
            try:
                num = float(str(value).strip())
            except (TypeError, ValueError):
                problems.append(f"第 {idx} 个条件要填数字（MB）")
                continue
            if num < 0:
                problems.append(f"第 {idx} 个条件不能是负数")
        else:
            if not _split_values(value):
                problems.append(f"第 {idx} 个条件要填至少一个值")
    if not isinstance(src.get("actions"), dict):
        problems.append("动作缺少")
    return problems


def normalize_context(item: Any) -> dict:
    """把 DiscoveredItem / DB 行 / 清单条目统一成判定用的上下文。"""
    if item is None:
        return {"title": "", "filename": "", "size_bytes": None, "source_id": "", "extension": ""}
    if isinstance(item, dict):
        data = dict(item)
    else:  # dataclass（DiscoveredItem）
        data = {
            "title": getattr(item, "title", ""),
            "filename": getattr(item, "filename", ""),
            "size_bytes": getattr(item, "size_bytes", None),
            "source_id": getattr(item, "source_id", ""),
        }
    filename = str(data.get("filename") or "")
    ext = str(data.get("extension") or "").lower()
    if not ext and filename:
        ext = os.path.splitext(filename)[1].lower()
    size = data.get("size_bytes")
    try:
        size = int(size) if size is not None and str(size) != "" else None
    except (TypeError, ValueError):
        size = None
    return {
        "title": str(data.get("title") or ""),
        "filename": filename,
        "extension": ext,
        "size_bytes": size,
        "source_id": str(data.get("source_id") or ""),
    }


def _check_condition(cond: dict, ctx: dict) -> tuple[bool, str]:
    ctype = str(cond.get("type") or "").strip()
    value = cond.get("value")
    label = CONDITION_LABELS.get(ctype, ctype)
    if ctype == "title_contains":
        want = _split_values(value)
        hit = [w for w in want if w and w.lower() in ctx["title"].lower()]
        return (bool(hit), f"{label} {want} → {'命中 ' + '、'.join(hit) if hit else '未命中'}")
    if ctype == "title_not_contains":
        want = _split_values(value)
        hit = [w for w in want if w and w.lower() in ctx["title"].lower()]
        return (not hit, f"{label} {want} → {'命中 ' + '、'.join(hit) + '（排除）' if hit else '未命中（通过）'}")
    if ctype == "ext_in":
        want = [w.lower().lstrip(".") for w in _split_values(value)]
        got = ctx["extension"].lstrip(".")
        return (got in want, f"{label} {want} → 实际 {got or '(无)'}")
    if ctype in ("size_min", "size_max"):
        if ctx["size_bytes"] is None:
            return (False, f"{label} {value} → 没有大小信息，不通过")
        mb = ctx["size_bytes"] / 1024 / 1024
        try:
            limit = float(str(value).strip())
        except (TypeError, ValueError):
            return (False, f"{label} {value} → 阈值不是数字，不通过")
        ok = mb >= limit if ctype == "size_min" else mb <= limit
        return (ok, f"{label} {limit:g}MB → 实际 {mb:.1f}MB → {'通过' if ok else '不通过'}")
    if ctype == "source_in":
        want = _split_values(value)
        return (ctx["source_id"] in want,
                f"{label} {want} → 实际 {ctx['source_id'] or '(无)'}")
    # 未知类型：不通过，并说明原因（绝不静默放行）
    return (False, f"未知条件类型 {ctype or '(空)'}，按不通过处理")


def evaluate_rule(rule: dict, ctx: dict) -> dict:
    """判定一条规则。返回带逐条原因的结果，界面直接显示 reasons。"""
    rule = normalize_rule(rule)
    results = []
    for cond in rule["conditions"]:
        ok, why = _check_condition(cond, ctx)
        results.append({"type": cond["type"], "value": cond.get("value"), "ok": ok, "why": why})
    if not results:
        matched = True
        summary = "没有条件 → 全部匹配"
    elif rule["logic"] == "or":
        matched = any(r["ok"] for r in results)
        summary = "任一条件满足即可（OR）"
    else:
        matched = all(r["ok"] for r in results)
        summary = "全部条件都要满足（AND）"
    return {
        "rule_id": rule["id"],
        "name": rule["name"],
        "enabled": rule["enabled"],
        "builtin": rule["builtin"],
        "logic": rule["logic"],
        "matched": bool(matched),
        "summary": summary,
        "conditions": results,
        "actions": rule["actions"],
    }


def evaluate(rules: Iterable[dict], item: Any) -> list[dict]:
    """全部规则的判定结果。停用的规则也会出现在结果里（matched=False），便于界面显示。"""
    ctx = normalize_context(item)
    out = []
    for rule in rules or []:
        rule_n = normalize_rule(rule)
        if not rule_n["enabled"]:
            out.append({
                "rule_id": rule_n["id"], "name": rule_n["name"], "enabled": False,
                "builtin": rule_n["builtin"], "logic": rule_n["logic"],
                "matched": False, "summary": "规则已停用", "conditions": [],
                "actions": rule_n["actions"],
            })
            continue
        out.append(evaluate_rule(rule_n, ctx))
    return out


def matched_rules(rules: Iterable[dict], item: Any) -> list[dict]:
    return [r for r in evaluate(rules, item) if r["matched"]]


def first_action(rules: Iterable[dict], item: Any) -> Optional[dict]:
    """第一条命中的规则的动作。没命中返回 None（= 不建任务）。"""
    for res in evaluate(rules, item):
        if res["matched"]:
            return res["actions"]
    return None


def describe_rule(rule: dict) -> str:
    """列表里的一行摘要。"""
    rule = normalize_rule(rule)
    if not rule["conditions"]:
        cond_text = "无条件（全部匹配）"
    else:
        joiner = " 或 " if rule["logic"] == "or" else " 且 "
        parts = []
        for cond in rule["conditions"]:
            label = CONDITION_LABELS.get(cond["type"], cond["type"])
            vals = _split_values(cond.get("value"))
            parts.append(f"{label} {'、'.join(vals) if vals else cond.get('value')}")
        cond_text = joiner.join(parts)
    act = rule["actions"]
    act_text = "建任务" if act["create_task"] else "只记录"
    if act["target_dir"]:
        act_text += f"；目录 {act['target_dir']}"
    return f"{cond_text} → {act_text}"


# ---------------------------------------------------------------- 持久化

def load_rules(conn, log: Optional[Any] = None) -> list[dict]:
    """从 `app_setting` 读规则。没存过 / 坏 JSON 时回落内置规则，绝不抛异常。"""
    from storage import database as db

    raw = db.get_setting(conn, RULE_SETTING_KEY)
    if not raw:
        return [dict(DEFAULT_RULE)]
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        if log:
            log("[规则] rules 配置不是合法 JSON，已回落内置规则")
        return [dict(DEFAULT_RULE)]
    if isinstance(data, dict) and isinstance(data.get("rules"), list):
        data = data["rules"]
    if not isinstance(data, list):
        return [dict(DEFAULT_RULE)]
    rules = [normalize_rule(r) for r in data if isinstance(r, dict)]
    if not any(r["builtin"] for r in rules):
        rules.insert(0, dict(DEFAULT_RULE))
    return rules


def save_rules(conn, rules: Iterable[dict]) -> list[dict]:
    """存规则。内置规则保底存在；返回实际写入的列表。"""
    from storage import database as db

    cleaned = [normalize_rule(r) for r in rules or []]
    if not any(r["builtin"] for r in cleaned):
        cleaned.insert(0, dict(DEFAULT_RULE))
    db.set_setting(conn, RULE_SETTING_KEY, json.dumps({"version": 1, "rules": cleaned},
                                                      ensure_ascii=False))
    return cleaned
