"""命名模板（P5 / T5.2）。

规则页早就能填 `naming`，但改造前只保存不生效——实际名字一直是
`merge_core.build_series_name` 猜出来的。这里让模板真正生效，同时把
"模板写错"变成可解释的错误，而不是在磁盘上造出怪名字。

设计取舍：
- **未知变量直接报错**（FRS §11 要求），不静默当空串——否则
  `{titel}` 这种手滑会得到一个空名字，用户还以为模板生效了。
- **字段缺失安全回退**：某个变量这个场景确实没有值（例如首建时没有
  `{filename}`），替换成空串；整体为空则回落到调用方给的默认名。
- **防路径穿越**：分隔符、盘符、`..`、Windows 保留名一律处理掉，
  并且结果只能是"一个文件名"，不能带目录。
"""

from __future__ import annotations

import datetime as _dt
import re
import string
from typing import Iterable, Optional

# 支持的变量（顺序即界面提示顺序）
VARIABLES = {
    "source": "来源名",
    "title": "剧名",
    "filename": "原文件名（不含扩展名）",
    "date": "当天日期 YYYY-MM-DD",
    "year": "年",
    "month": "月",
    "episodes": "集数区间（如 39-42）",
}

MAX_STEM = 120

_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_DOTS = re.compile(r"\.{2,}")

# Windows 设备名（带扩展名也不行，`CON.mp4` 同样不可用）
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class NamingError(ValueError):
    """模板本身写错了（未知变量、非法格式）。界面应当直接提示。"""


def variables_of(template: str) -> list[str]:
    """抽出模板里的变量名。格式非法（`{a:b}`、`{a!r}`、未闭合）抛 NamingError。"""
    names: list[str] = []
    try:
        parsed = list(string.Formatter().parse(template or ""))
    except ValueError as exc:
        raise NamingError(f"模板括号不配对：{exc}") from exc
    for _literal, field, spec, conversion in parsed:
        if field is None:
            continue
        if conversion or spec:
            raise NamingError(f"不支持格式说明符：{{{field}}}，只写变量名即可")
        if not field:
            raise NamingError("模板里有空的 {}")
        if field not in VARIABLES:
            allowed = "、".join("{" + k + "}" for k in VARIABLES)
            raise NamingError(f"未知变量 {{{field}}}，可用：{allowed}")
        names.append(field)
    return names


def validate(template: str) -> list[str]:
    """界面校验用：返回问题列表，空列表表示可用。永不抛异常。"""
    text = str(template or "").strip()
    if not text:
        return []
    problems: list[str] = []
    try:
        variables_of(text)
    except NamingError as exc:
        problems.append(str(exc))
    if "/" in text or "\\" in text:
        problems.append("模板里不能出现路径分隔符，名字只是一个文件名")
    return problems


def sanitize(stem: str, limit: int = MAX_STEM) -> str:
    """把渲染结果收敛成一个安全的文件名主干。"""
    text = str(stem or "")
    text = _ILLEGAL.sub("", text)
    text = _DOTS.sub(".", text).strip()
    text = text.strip(" .")
    if text in {"", ".", ".."}:
        return ""
    base = text.split(".")[0].strip().upper()
    if base in _RESERVED:
        text = "_" + text
    if len(text) > limit:
        text = text[:limit].rstrip(" .")
    return text


def build_context(title: str, source: str = "", filename: str = "",
                  episodes: str = "", when: Optional[_dt.date] = None) -> dict:
    day = when or _dt.date.today()
    return {
        "source": str(source or ""),
        "title": str(title or ""),
        "filename": str(filename or ""),
        "episodes": str(episodes or ""),
        "date": day.strftime("%Y-%m-%d"),
        "year": day.strftime("%Y"),
        "month": day.strftime("%m"),
    }


def render(template: str, context: dict) -> str:
    """渲染模板。未知变量抛 NamingError；缺值的变量算空串。"""
    text = str(template or "").strip()
    if not text:
        return ""
    variables_of(text)  # 先做一次校验，保证错误信息是"模板问题"而不是 KeyError
    values = {}
    for name in variables_of(text):
        raw = context.get(name)
        values[name] = "" if raw is None else str(raw)
    try:
        return string.Formatter().vformat(text, (), values)
    except (KeyError, IndexError, ValueError) as exc:  # 理论上到不了这里
        raise NamingError(f"模板渲染失败：{exc}") from exc


def build_stem(template: str, context: dict, fallback: str = "") -> tuple[str, str]:
    """返回 (文件名主干, 说明)。模板为空或渲染结果为空时回落到 `fallback`。

    说明串用于日志：``template`` / ``fallback`` / ``sanitized``，
    让人一眼看出这次名字是模板给的还是回退的。
    """
    note = "fallback"
    stem = ""
    if str(template or "").strip():
        stem = sanitize(render(template, context))
        note = "template"
        if not stem:
            note = "fallback"
    if not stem:
        stem = sanitize(fallback)
    if not stem:
        stem = "未命名"
    return stem, note


def describe(template: str) -> str:
    """规则页/设置页的一行提示。"""
    text = str(template or "").strip()
    if not text:
        return "未设置（沿用原有命名）"
    problems = validate(text)
    if problems:
        return "模板有问题：" + "；".join(problems)
    used: Iterable[str] = variables_of(text)
    return f"变量 {len(list(used))} 个，示例：" + render(text, build_context(
        "示例剧名", source="柚子", filename="示例剧名1-38", episodes="39-40"))
