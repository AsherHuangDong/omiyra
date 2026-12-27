# -*- coding: utf-8 -*-
"""ID 生成。全部由内容派生，同一输入永远得到同一个 id（重复入库不会翻倍）。"""
from __future__ import annotations

import hashlib


def _sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def source_row_id(name_or_key: str) -> str:
    return "src-" + _sha1(str(name_or_key)).hexdigest()[:12]


def item_row_id(source_id: str, stable_key: str) -> str:
    return "di-" + _sha1(f"{source_id}|{stable_key}")[:16]
